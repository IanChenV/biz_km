"""工具协议、注册表与参数闸：模型说出来的每个参数名，在执行之前都要被认一次。

这一层存在的唯一理由是：**模型输出的那段 JSON 是不可信输入**。它可能拼错参数名，也可能被
知识库正文里的提示注入劝着多塞一个 `user_id`。两种下场都不该是「工具照着跑」，所以闸只有
两道，而且都在触网/执行之前：

- **注册期**（`ToolSpec.__post_init__` / `ToolRegistry`）：名字、描述、参数形状、身份字段、
  重名。能在这里拒的不留到运行期——`Settings` 那批跨字段校验的教训是「晚一层的报错没有
  『这是配错』这个形状」，而注册期拒掉的代价只是一行代码。
- **运行期**（`ResolvedTool.call` → `ToolSpec.select`）：未知键、缺必填、类型不符、enum 越界。
  未知键**必须拒而不是忽略**：静默忽略等于把「模型编了一个参数」变成一次成功的工具调用，
  而那正是注入的目标形态。

七条会被写歪的口径，各有用例：

1. **本层只守得住 `string / integer / boolean` 三种标量参数，其余形状在注册期就拒。**
   放过一个 `array` 或嵌套 `object`，运行期的闸对它一无所知而工具照收——那是把「这个参数
   我们守不住」写成静默事实。MCP 桥因此会拒掉真服务器上带数组参数的工具，这是**有意的
   fail-closed**（MCP 桥的转换期复用 `gate.py` 同一套判据）。同族：`{"type": ["string",
   "null"]}` 这种 JSON Schema 的 nullable 写法、`{"type": "STRING"}` 都拒，拒因是「本层守不住」
   而不是「不认识」。
2. **`bool` 不是 `integer`。** Python 里 `isinstance(True, int)` 为真，按声明类型判时必须单独
   挡布尔（与 `services/acl/principals.py:principal_ref` 挡 `bool` 同一处坑）。放过它的形状是
   「声明 `months: integer`，模型给 `true`，工具收到 `1`」——一次合法而完全错误的查询。
3. **身份判定住在 `gate.py`，且比对前先归一化。** `userId` / `open_userid` / `knowledgeBaseId`
   与 `user_id` 是同一个意思；只比字面写法的话，外部 server 的 schema（JSON Schema 生态的
   主流命名正是 camelCase）会整批过闸。
4. **`parameters` 存的是注册期重建的只读副本，不是调用方那个映射。** frozen+slots 只挡属性
   重绑，挡不住映射内容——留一个活字典，「加一个宽化的键」就对**后续所有问答**生效，而那
   正是运行期闸唯一的绕过路径。副本同时是一次关键字白名单：远端 schema 里我们没审过的
   `default` / `const` / `$ref` / `examples` 不会原样发给模型。
5. **报错点名参数与参数名，但不回显收到的值。** 值可能是从库里抄出来的一段正文（注入的载体），
   而这条报错会跟着日志出去、也可能被回灌进下一轮提示。参数名**必须**回显（不点名就没法修），
   因此它要过 `gate.echo` 转义并限量。
6. **两种失败不是两种读者。** `ToolArgumentError` 是 `ValueError` 一族（我们的提示词写得不死或
   模型没听话），`ToolExecutionError` 才是 `UpstreamError`（502，业务系统真的挂了）。合成一类的
   话，「模型老是编错参数」就会出现在 5xx 里，把真实的上游故障淹掉——分界同 `workers/errors.py`
   的纪律。模型把 `arguments` 回成 JSON 字符串是常态而不是边角，那也归 `ToolArgumentError`：
   落错异常族的表现是节点接不住它、最后穿成 500。
7. **执行只有一个入口。** `ToolRegistry.resolve` 返回 `ResolvedTool`，它的 `call` 里 `select`
   排在 `run` 前面，且**没有别的办法跑到 `run`**。留一个 `get()` 返回裸 `Tool`，下一个写图节点
   的人写成 `tool.run(model_args, actor)` 就直接把模型的原始 JSON 交出去——`select` 层的所有
   守卫一条都不会触发，而这条越权路径在测试里看起来完全正常。

`ToolResult` 把「给模型看的字符串」与「给我们用的结构化产物」分成两个键，不合并：合并之后
最终装配只能从那段按「模型看得懂就够」截断的文本里反解超标结论，反解出来的一定是残缺事实。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, NoReturn, Protocol

from kb.core.errors import UpstreamError

from .gate import canonical, check_identifier, echo, identity_offenders

if TYPE_CHECKING:
    from kb.services.retrieval.citations import Citation

    from .context import ActorContext

#: 本层能守住形状的标量类型。`number` 不在里面是刻意的：浮点会直接改变数值结论
#: （超标判定用整数分就是为这个），放一个 `number` 参数进来等于在数值后门边上再开一扇窗。
#: `array` / `object` / `null` 同理——见模块 docstring 第 1 条。
_SUPPORTED_TYPES = ("string", "integer", "boolean")

#: 声明里**认识并会转发给模型**的键。其余键（`default` / `const` / `format` / `$ref` /
#: `examples`）来自别人写的 schema：我们既没审过也不会在运行期执行它们，转发出去等于让
#: 第三方替我们写提示词，而且长度没有上限。
_PROPERTY_KEYS = frozenset({"description", "enum", "type"})

#: 描述的长度上限（工具描述与参数描述同一个数）。描述是模型选工具的唯一依据，一条无界的
#: 远端描述挤掉的是**别的工具**的可见性，所以拒在注册期而不是截断——截断是静默改语义。
_DESCRIPTION_MAX_CHARS = 2048

#: 一条报错里最多点名几个未知键：定位够用，又不让模型写的键名把日志撑满。
_MAX_ECHOED_KEYS = 4


class ToolArgumentError(ValueError):
    """模型给出的参数不符合工具声明的形状。

    裸 `ValueError` 一族而不是 `AppError` 子类：那是**我们这一侧**的形状问题（提示词不够死、
    或模型没听话），不是「库里的现状与前提对不上」的 409，也不该是 5xx。调用点把它回灌成一句
    固定话术让模型重试，同时发 `tool_arguments_rejected` 降级码——**不回灌异常原文**
    （`llm/call.py` 的「message 里没有上游原文」同一 doctrine）。
    """


class ToolExecutionError(UpstreamError):
    """工具依赖的业务系统失败。HTTP 502。

    与 `UpstreamError` 分开一个 `code`：「百炼没答」与「报销系统没答」在告警面板上是两组人、
    两种处置。`detail` 只进日志（`core/errors.py`），所以它可以带工具名与错误类别，
    但**不带**上游原文、不带报销明细。
    """

    code = "tool_failed"


def _frozen(value: Any) -> Any:
    """递归冻结核：映射变 `MappingProxyType`，序列变 `tuple`。

    docstring 第 4 条的实现处。只冻一层是不够的：`enum` 若存成调用方那个 list，对方
    `append` 一下就翻掉了注册期的取值裁决，而我们这边看不出一个字。

    **今天这层递归杀不掉任何用例**——`_normalized_property` 重建后的三个键里，`type` 与
    `description` 是 `str`、`enum` 已是 `tuple`，没有一个可变对象留到这里。它守的是「日后白名单
    加键」那一步（`default` / `pattern` 这类直接透传原值的键一加进来，不递归就是留活引用），
    读代码时不要把它当成已有用例覆盖的防线，也不要用例去凑一个假命中。
    """
    if isinstance(value, Mapping):
        return MappingProxyType({str(key): _frozen(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_frozen(item) for item in value)
    return value


def _plain(value: Any) -> Any:
    """`_frozen` 的逆：交出去一份可序列化的新副本（`MappingProxyType` 进 JSON 编码器不一定顺）。"""
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_plain(item) for item in value]
    return value


def _as_names(keys: Sequence[str]) -> str:
    """把一批（模型可控的）名字渲染成报错片段：逐个转义，超出限量只报计数。"""
    shown = ", ".join(echo(key) for key in keys[:_MAX_ECHOED_KEYS])
    hidden = len(keys) - _MAX_ECHOED_KEYS
    return shown if hidden <= 0 else f"{shown} 等 {len(keys)} 个"


def _is_container(value: Any) -> bool:
    """是不是「还嵌着一层」的值。

    `str` 与 `bytes` 在 Python 里也是 `Sequence`——本模块已经在 `_as_tuple` 的 docstring 里
    记过这个形状（`codes="tool_unavailable"` 会被 iterate 成 17 个单字符），判容器时必须一起排除，
    否则一个合法的字符串 enum 取值会被当成嵌套声明而整条注册失败。
    """
    return isinstance(value, (Mapping, Sequence)) and not isinstance(value, (str, bytes))


def _checked_enum(name: str, declared: str, raw: Any) -> tuple[Any, ...]:
    """枚举声明的三种坏形状都在注册期拒，不留到运行期「当没声明」。

    运行期判 `value in allowed` 之前若不看声明的形状，一个 `set` 或裸字符串的 enum 会让整条
    取值闸被跳过——声明者以为限制了取值，实际什么都没限。
    """
    if isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence) or not raw:
        msg = f"参数 {name} 的 enum 形状本层守不住：须是非空的取值序列"
        raise ValueError(msg)
    values = tuple(raw)
    for value in values:
        if _is_container(value) or not _type_matches(declared, value):
            msg = f"参数 {name} 的 enum 取值与声明的 {declared} 不符"
            raise ValueError(msg)
    return values


def _normalized_property(name: str, raw: Any) -> dict[str, Any]:
    """认下一个参数声明并返回**新建的**字典；认不出的当场拒。

    新建而不是拷贝：调用方（尤其 MCP 桥）手里的字典来自服务器，它之后被改动就会让我们注册期
    做过的裁决与实际发给模型的内容对不上。也是白名单：只有 `_PROPERTY_KEYS` 里的键进得去。
    """
    if not isinstance(raw, Mapping):
        msg = f"参数 {name} 的声明不是对象"
        raise ValueError(msg)
    declared = str(raw.get("type") or "")
    if declared not in _SUPPORTED_TYPES:
        supported = " / ".join(_SUPPORTED_TYPES)
        msg = f"参数 {name} 的类型 {declared or '(未声明)'} 本层守不住，只接受 {supported}"
        raise ValueError(msg)

    out: dict[str, Any] = {"type": declared}
    description = raw.get("description")
    if description is not None:
        if not isinstance(description, str):
            msg = f"参数 {name} 的说明不是字符串：它会原样进模型的 tools 数组"
            raise ValueError(msg)
        if len(description) > _DESCRIPTION_MAX_CHARS:
            msg = f"参数 {name} 的说明超过 {_DESCRIPTION_MAX_CHARS} 字符"
            raise ValueError(msg)
        out["description"] = description
    if "enum" in raw:
        out["enum"] = _checked_enum(name, declared, raw["enum"])
    return out


def _type_matches(declared: str, value: Any) -> bool:
    if declared == "string":
        return isinstance(value, str)
    if declared == "boolean":
        return isinstance(value, bool)
    # integer：`bool` 是 `int` 的子类，不单独挡就会让 `true` 顶替 `1`（docstring 第 2 条）。
    return isinstance(value, int) and not isinstance(value, bool)


def _as_tuple(what: str, value: Any) -> tuple[Any, ...]:
    """结果里的容器字段收敛成 tuple，并拒字符串。

    `codes="tool_unavailable"` 是个合法的非空 str，下游 `for code in result.codes` 会读出
    17 个单字符码进响应 meta——frozen 对那个字段就只剩装饰意义了。
    """
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        msg = f"工具结果的 {what} 须是取值序列"
        raise ValueError(msg)
    return tuple(value)


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """一个工具对模型的声明：名字、说明、参数形状、必填集。

    `parameters` 存的是**注册期规范化后的只读副本**，不是调用方交进来的那个映射——两份真相
    在这里的具体坏处见 `_normalized_property` 与模块 docstring 第 4 条。声明顺序按参数名升序
    固化进 `payload()`，否则同一个工具两次问答给模型的 `properties` 顺序不同，缓存与
    「同一问题两次结果」都白搭。
    """

    name: str
    description: str
    parameters: Mapping[str, Any] = field(default_factory=dict)
    required: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        check_identifier("工具名", self.name)
        if not self.description.strip():
            msg = (
                f"工具 {self.name} 没有描述：模型据描述选工具，"
                "空描述是一条注册得上但永远选不到的工具"
            )
            raise ValueError(msg)
        if len(self.description) > _DESCRIPTION_MAX_CHARS:
            msg = (
                f"工具 {self.name} 的描述超过 {_DESCRIPTION_MAX_CHARS} 字符："
                "长描述挤掉的是别的工具在模型眼前的可见性"
            )
            raise ValueError(msg)

        raw = self._string_keyed()
        offenders = identity_offenders(raw)
        if offenders:
            names = ", ".join(echo(item) for item in sorted(offenders))
            msg = (
                f"工具 {self.name} 的参数里出现身份字段：{names}"
                "——身份只来自 ActorContext，绝不由模型填"
            )
            raise ValueError(msg)

        normalized: dict[str, Any] = {}
        for key, value in raw.items():
            check_identifier("参数名", key)
            normalized[key] = _frozen(_normalized_property(key, value))

        required = tuple(str(item) for item in self.required)
        undeclared = [item for item in required if item not in normalized]
        if undeclared:
            msg = f"工具 {self.name} 把未声明的参数列为必填：{_as_names(undeclared)}"
            raise ValueError(msg)

        object.__setattr__(self, "parameters", MappingProxyType(normalized))
        object.__setattr__(self, "required", required)

    def _string_keyed(self) -> dict[str, Any]:
        """参数字典的键必须是字符串，且归一化后不能互相撞名。

        非字符串键能注册成功、然后在每次问答的装配点炸（`sorted()` 比不了 `None` 与 `int`）。

        撞名那一半是真判据，不是卫生：`{"file_id": …, "fileId": …}` 是两个**不同的字典键**、
        同一个字段。两份声明各自都过形状闸，于是：

        - `select` 按精确键筛，所以模型填中哪一份**不由我们定**。填 `fileId` 时那份声明的
          `enum` 就是被消费的约束，而我们把必填写在了 `file_id` 上——「必填」变成一条没人执行的
          声明，缺参回灌 `ToolArgumentError` 时话术点名的还是模型看不见的那个键。
        - 同一份 payload 里出现两个只差大小写的字段，供应商的 JSON Schema 校验器不必与我们
          同源；它按自己的规则合并或拒收，那条 400 会被 classify 成 `BAD_REQUEST → FAIL_FAST`，
          看起来像模型抽风。

        身份闸挡不住这一支（它按 canonical 比对，两种写法都已经在册或都不在册），所以它只能在
        注册期关：留到运行期就成了「远端多声明一个同形键，就能挑一份约束宽松的声明」。

        空串不参与撞名：`"_"` 与 `"!"` 归一后都是空串，但它们的真问题是形状（`NAME_PATTERN`），
        报成「撞名」会把人要修的字段指向错的地方。
        """
        out: dict[str, Any] = {}
        seen: dict[str, str] = {}
        for raw_key, value in dict(self.parameters).items():
            if not isinstance(raw_key, str):
                msg = f"工具 {self.name} 的参数名 {echo(raw_key)} 不是字符串"
                raise ValueError(msg)
            folded = canonical(raw_key)
            clash = seen.get(folded)
            if clash is not None:
                msg = (
                    f"工具 {self.name} 的参数名 {echo(clash)} 与 {echo(raw_key)} "
                    "归一化后同名：上游会把它们当同一个字段，我们校验的只是其中一份"
                )
                raise ValueError(msg)
            if folded:
                seen[folded] = raw_key
            out[raw_key] = value
        return out

    def select(self, arguments: Mapping[str, Any]) -> dict[str, Any]:
        """把模型给的参数按声明筛成一份**新**字典；任何越界都拒。

        不改入参、也不把入参交出去：节点会把同一份 arguments 既喂工具又记进轨迹。
        """
        if not isinstance(arguments, Mapping):
            # provider 把 arguments 回成 JSON 字符串是常态；解析在决策通路那一侧做，
            # 走到这里还不是对象就是装配点的 bug，但它必须落 `ToolArgumentError` 这一族。
            self._reject(f"参数集不是对象（收到 {type(arguments).__name__}）")

        given = {str(key): value for key, value in arguments.items()}
        unexpected = sorted(set(given) - set(self.parameters))
        if unexpected:
            self._reject(f"收到不认识的参数：{_as_names(unexpected)}")
        absent = [key for key in self.required if key not in given]
        if absent:
            self._reject(f"缺少必填参数：{', '.join(absent)}")
        nulled = [key for key in self.required if given.get(key) is None]
        if nulled:
            # 与「没给」分开说：那是模型真的给了 null，处置是提示词要把可空性写死，
            # 报「缺少」会把排查方向带偏到参数名拼写上。
            self._reject(f"必填参数给了空值：{', '.join(nulled)}")
        blank = [
            key
            for key in self.required
            if isinstance(given.get(key), str) and not given[key].strip()
        ]
        if blank:
            # 空白串往下走是检索层的 422（`RetrievalQuery`），那是一次「整轮问答失败」，
            # 而正确的处置是回灌话术让模型重答一次。
            self._reject(f"必填参数是空白串：{', '.join(blank)}")

        picked: dict[str, Any] = {}
        for key in sorted(given):
            picked[key] = self._checked(key, self.parameters[key], given[key])
        return picked

    def _checked(self, key: str, schema: Mapping[str, Any], value: Any) -> Any:
        """认类型与 enum。

        可空的**非枚举**参数把 `None` 原样交出去：可空性是工具自己的语义。但声明了取值的参数
        不收 `None`——`null` 不是那个取值集里的一个值，「省略这个键」与「显式给 null」在这里
        必须分开，否则工具里要用两种写法表达同一个意思。
        """
        declared = str(schema.get("type"))
        allowed = schema.get("enum")
        if value is None:
            if allowed is not None:
                self._reject(f"参数 {key} 声明了取值集，不接受空值")
            return None
        if not _type_matches(declared, value):
            self._reject(f"参数 {key} 应为 {declared}")
        if allowed is not None and value not in allowed:
            self._reject(f"参数 {key} 不在允许的取值里")
        return value

    def _reject(self, why: str) -> NoReturn:
        msg = f"工具 {self.name} 的参数被拒：{why}"
        raise ToolArgumentError(msg)

    def payload(self) -> dict[str, Any]:
        """发给模型的一枚 `tools` 条目（OpenAI function calling 的形状）。

        拼装只有这一处：调用点各拼一遍，迟早出现「一处带 `type: function`、一处不带」这种
        上游按整批拒的分裂。返回的是新字典，调用方改它改不到注册表里的声明。
        """
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": {
                    "type": "object",
                    "properties": {
                        key: _plain(self.parameters[key]) for key in sorted(self.parameters)
                    },
                    "required": list(self.required),
                },
            },
        }


@dataclass(frozen=True, slots=True)
class ToolResult:
    """一次工具调用的产出。

    各键分开，各有各的读者：`model_text` 只给模型（会被按 `agent_tool_result_max_chars`
    截断），`facts` 与 `citations` 只给我们（进最终装配与落库账目），`codes` 给运维与响应 meta。
    `ok=False` 必须带至少一个码——「失败但零线索」是本轮最反对的静默形状。

    `resolved_arguments` 是给**轨迹**的第五个读者（定案 12）：工具把声明里的相对取值翻译成具体
    取值后（哨件 `current` → `2026-12`），审计必须记实际查询的那个值。它由 `ResolvedTool.call`
    合并进 `ToolInvocation.arguments`，且只许覆盖**已声明的**参数名——一个工具能往轨迹里塞任意
    键，就等于绕过了「身份结构上没有入口」这条（定案 7），而 `audit_log.detail` 正是从这份参数
    渲染的。不合并进模型看到的那份文本：模型该看到的与轨迹该记的是两件事。
    """

    model_text: str
    ok: bool = True
    facts: tuple[str, ...] = ()
    citations: tuple[Citation, ...] = ()
    codes: tuple[str, ...] = ()
    resolved_arguments: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.model_text.strip():
            msg = "工具结果没有文本：回灌一段空内容让模型白烧一次调用配额"
            raise ValueError(msg)
        object.__setattr__(self, "facts", _as_tuple("facts", self.facts))
        object.__setattr__(self, "citations", _as_tuple("citations", self.citations))
        object.__setattr__(self, "codes", _as_tuple("codes", self.codes))
        object.__setattr__(self, "resolved_arguments", _frozen(self.resolved_arguments))
        if not self.ok and not self.codes:
            msg = "工具结果标记为失败却没有降级码"
            raise ValueError(msg)


class Tool(Protocol):
    """一个工具：一份声明加一次执行。

    `run` 收到的 `arguments` 已经过 `spec.select` 筛过，所以实现里不必再校验一遍，也不必再防
    一次身份：身份只在 `actor` 里，`arguments` 结构上就没有那个通道。**执行请走
    `ToolRegistry.resolve(...).call(...)`**，不要直接调这个方法——见 `ResolvedTool` 与模块
    docstring 第 7 条。
    失败要么抛 `ToolExecutionError`（上游挂了，节点翻成固定话术 + 降级码），要么照实冒泡
    （本层 bug）。这里刻意不给「什么异常都兜」的口子——本轮反对 langgraph `ToolNode` 的
    `handle_tool_errors=True`，反对的正是那个把错误类别洗掉的默认值。
    """

    @property
    def spec(self) -> ToolSpec:
        """**只读**成员，这是承重的而不是风格（2026-12-22 起）。

        写成可写变量 `spec: ToolSpec` 时，mypy 只接受「可赋值的 `spec`」的实现，而
        `frozen=True` 的 dataclass 交出来的是**只读属性**，于是 `McpTool` 在本协议眼里
        不合规：`build_agent_nodes` 把桥来的工具拼进列表那一刻报
        `Protocol member Tool.spec expected settable variable, got read-only attribute`
        ——红在我方装配点上，看着像桥交错了类型，实际是协议要得比用法多。

        收窄成只读不丢任何保障：全仓没有一处经 `Tool` 类型的变量写过 `spec`（按「给 spec
        赋值」那个写法扫 `src/` 与 `tests/`，命中全在各实现自己的 `__init__` 里，那是
        `ExpenseTool.spec` 而不是 `Tool.spec`），而注册表第一件事就是把这份声明**抄进
        `ResolvedTool`**（见 `ToolRegistry.__init__`），所以「声明只在注册期读一次」本来
        就是这个协议的用法。改回可写变量会把 `McpTool` 逼成非 frozen——那是为了让类型
        检查看着舒服而放弃一个不变量，方向反了。
        """
        ...

    def run(self, arguments: dict[str, Any], actor: ActorContext) -> ToolResult: ...


@dataclass(frozen=True, slots=True)
class ToolInvocation:
    """一次执行的产物：筛过的参数与结果，两份都要能进轨迹而不必事后重算。

    `arguments` 是**筛过**的那份——轨迹若记模型原始 JSON，一条被拒的 `user_id` 就同时存在于
    「模型说了」与「我们执行了」两种读数里，事后排查分不清。
    """

    arguments: Mapping[str, Any]
    result: ToolResult


class ResolvedTool:
    """名字已经认过之后的唯一执行入口：`select` 排在 `run` 前面，且没有第二条路。

    它持有的 `spec` 是**注册期各读一次**的那份声明，不是每次去 `tool.spec` 现取：否则
    「审计时声明是 A、执行时声明是 B」是可以发生的，而 A 才是那批参数名被逐条判过的依据。
    """

    __slots__ = ("_run", "spec")

    def __init__(
        self,
        spec: ToolSpec,
        run: Callable[[dict[str, Any], ActorContext], ToolResult],
    ) -> None:
        self.spec = spec
        self._run = run

    def call(self, arguments: Mapping[str, Any], actor: ActorContext) -> ToolInvocation:
        picked = self.spec.select(arguments)
        # 工具拿副本：`select` 已经交了新字典，这里再拷一次是因为节点会把 `picked` 同时记进
        # 轨迹——工具若就地改它，轨迹就说谎了。
        result = self._run(dict(picked), actor)
        return ToolInvocation(arguments=self._recorded(picked, result), result=result)

    def _recorded(self, picked: Mapping[str, Any], result: ToolResult) -> Mapping[str, Any]:
        """把工具翻译过的取值并进轨迹参数，并挡「往轨迹里塞声明外的键」。

        合并而不是替换：哨件只有被翻译成 `2026-12` 才是可查的审计事实（定案 12），但参数集本身
        仍以 `select` 筛过的那份为准——否则一个工具只要多回一个键，就能让 `audit_log.detail` 出现
        一个从没被身份闸判过的参数名（定案 7 的绕行路径，且运行时零报错）。
        越界键抛裸 `ValueError` 而不是 `ToolArgumentError`：模型没有能力写出这个键，它是工具作者的
        bug，不该被节点当一次「可回灌的参数错误」重问一遍。
        """
        extra = sorted(set(result.resolved_arguments) - set(self.spec.parameters))
        if extra:
            msg = f"工具 {self.spec.name} 往轨迹里写了未声明的参数：{_as_names(extra)}"
            raise ValueError(msg)
        return MappingProxyType({**picked, **result.resolved_arguments})


class ToolRegistry:
    """按名字持有工具，并把声明拼成发给模型的那份 `tools`。

    重名**拒**而不是后者覆盖前者：覆盖之后「这个工具跑谁的代码」取决于注册顺序，而 MCP 桥上
    两个 server 各有一个 `search` 恰好就是这个形状（适配包 `tool_name_prefix` 默认 `False`）。
    """

    __slots__ = ("_by_name", "names")

    def __init__(self, tools: Sequence[Tool] = ()) -> None:
        by_name: dict[str, ResolvedTool] = {}
        for tool in tools:
            resolved = ResolvedTool(tool.spec, tool.run)
            name = resolved.spec.name
            if name in by_name:
                msg = f"工具名重复：{name}——后者覆盖前者会让「这个工具跑谁的代码」取决于注册顺序"
                raise ValueError(msg)
            by_name[name] = resolved
        self._by_name = by_name
        #: 声明序而不是字典序：它决定 `tools` 数组的顺序，进而影响并列时的选择偏好。
        self.names = tuple(by_name)

    def __len__(self) -> int:
        return len(self._by_name)

    def resolve(self, name: str) -> ResolvedTool | None:
        """按名取执行入口；**未注册的名字返回 None 而不是抛**。

        调用点是「模型报了一个我们没给过的工具名」，那是一条要回灌固定话术 + 发降级码的
        事实，不是一个异常——由节点裁决（「未知工具」分支）。
        """
        return self._by_name.get(name)

    def payloads(self) -> list[dict[str, Any]]:
        return [resolved.spec.payload() for resolved in self._by_name.values()]


__all__ = [
    "Tool",
    "ToolArgumentError",
    "ToolExecutionError",
    "ToolInvocation",
    "ToolRegistry",
    "ToolResult",
    "ToolSpec",
]
