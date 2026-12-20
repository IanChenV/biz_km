// 统一响应信封的镜像。真值源是后端 `src/kb/core/errors.py:error_envelope`（全仓唯一构造点），
// 对外形状的记录在 `docs/api.md`「统一响应信封」一节。
//
// 三件事容易被写歪，所以这里只放类型不做转换：
// 1. 成功体是 `{success, data, meta?}`，**没有 error 键**；失败体是 `{success, error}`，
//    **没有 data 键**。把两侧都声明成必填会让调用方写出永远走不到的分支。
// 2. `meta.problems` 只有形状校验失败（422）才有，且它不回显提交值（后端定案）。
// 3. `x-request-id` 不在信封里，它是响应头，抓进 ApiError 当「排障码」展示。

/** 失败体的 error 对象。code 是可分支的稳定标识，message 是面向人的话术。 */
export interface ErrorBody {
  code: string;
  message: string;
}

/**
 * 422 的逐字段原因。`field` 是 pydantic 的字段路径，`reason` 是 pydantic 的**整句 `msg`**
 * （`src/kb/core/errors.py` 的 `_validation_error` 取 `err["msg"]`，例如
 * 「Input should be greater than 0」），**不是短码**——全仓页面只把它原样画出来，
 * 不许按它分支：那是会随 pydantic 版本改写的英文句子，不是稳定标识。
 */
export interface Problem {
  field: string;
  reason: string;
}

/**
 * 信封的 `meta`。**五格是全集，不是可选清单的前缀**——由 `src/kb/api/**` 现量得出，
 * 且有一发闸（`tests/test_frontend_stub_contract.py`）逐字对拍，多一格少一格都红。
 *
 * 这里曾经有过 `page_size` 与 `total` 两格，两格都没有后端来源：`page_size` 来自
 * `.claude/rules/http-entry.md` 里一句从写下那天起就没被代码兑现过的话，`total` 来自
 * 「分页响应一般都有总数」的惯性。后果不是崩而是放行——界面可以理直气壮地渲染
 * 「共 N 条」或「每页 100 条」，而真服务端那两格恒 undefined。
 * 分页信号只有 `has_more` 加一枚方向明确的游标，总数一律不交（口径见 `docs/api.md` 各列表小节）。
 *
 * 三枚游标是**三个方向不同的键，不是一套命名的重复**：`next_before_id` 降序（文档），
 * `next_after_id` 升序按 id（知识库与名册），`next_after_ordinal` 升序但**序标键不是 id**
 * （问答消息按会话内 `ordinal` 排，`GET /v1/qa-sessions/{session_id}/messages`）。
 * 最后一枚 2026-12-18 随两枚历史读端进来；它把「全仓 `meta` 的键全集是四枚」那句否证了，
 * 那句话与它的连带见 `rules/http-entry.md` 与 `rules/web.md`。
 */
export interface Meta {
  has_more?: boolean;
  next_before_id?: number | null;
  next_after_id?: number | null;
  next_after_ordinal?: number | null;
  problems?: Problem[];
}

export interface Envelope<T> {
  success: boolean;
  data?: T;
  error?: ErrorBody;
  meta?: Meta;
}

/**
 * 一次失败请求的完整读数。
 *
 * `status` 与 `code` 都要留着：本仓有意存在「同码不同 HTTP」（401 里按修复动作分码）与
 * 「同 HTTP 不同码」（409 的 permanent 与 retryable 分码），只留一个就丢了一半可分支性。
 */
export class ApiError extends Error {
  readonly code: string;
  readonly status: number;
  readonly requestId: string | null;
  readonly problems: Problem[];
  readonly data: unknown;

  constructor(args: {
    code: string;
    message: string;
    status: number;
    requestId: string | null;
    problems?: Problem[];
    data?: unknown;
  }) {
    super(args.message);
    this.name = 'ApiError';
    this.code = args.code;
    this.status = args.status;
    this.requestId = args.requestId;
    this.problems = args.problems ?? [];
    this.data = args.data;
  }

  /** 错误面板副标题：有排障码就带，没有就不假装一定有。 */
  get traceHint(): string {
    return this.requestId ? `排障码 ${this.requestId}` : '本次请求未返回排障码';
  }
}

export function isApiError(value: unknown): value is ApiError {
  return value instanceof ApiError;
}
