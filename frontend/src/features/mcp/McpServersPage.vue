<!--
  第 9 面：MCP 管理页。消费的端点：`GET /v1/mcp/servers`、
  `POST /v1/mcp/servers/{server}/probe`（契约在 `docs/api.md` 两小节，服务层口径的 canonical
  在 `services/mcp/reads.py` 模块头，本文件不复述它们）。

  六件事在这一页上必须是**看得见的**，而不只是代码里做对了：

  1. **两栏不合并**。「上一轮问答」答的是「刚才那次真问答里它被用上没有」，
     「手点探针」答的是「它现在还行不行」。合成一栏就会让一次成功的探针盖掉
     「问答链上它其实一直被闸挡住」这件事——那是这一页存在的唯一理由被删掉。
  2. **列表一次都不起子进程**：它是「刷新一下页面」的后端。花钱的那一跳由人点名，
     所以那一枚按钮不在自动刷新里被顺带按下。
  3. **`env` 只交键名**：值是凭据，而这份响应会把配置原样回显给界面。所以这里只有键名，
     且**不许**拿它拼一条可复制的命令行（那会把键名格变回值格）。
  4. **连不上是 200**：探针没有「回答」可以少一批工具，所以失败不走 HTTP 错误码，
     而是走那一栏的 `verdict` / `stage`。于是这一页没有「探针失败」这个分支，
     只有「HTTP 层没走通」（404 / 409 / 403）那一族。
  5. **这是进程级事实，不是租户事实**：`AGENT_MCP_SERVERS` 是进程 env，库里没有租户列，
     所以另一租户的超管读到的是同一份声明。页面直说这一点，不假装按租户过滤——
     假装过滤的症状是把别人的配置说成「没有配」。
  6. **空声明与没读出来是两句话**：`servers: []` + 200 是「这个进程没配 MCP」，
     读失败则是另一件事。两者都渲染成空表就是把运维故障说成业务现状（全局硬规矩 10）。

  放行集只有 `super_admin`，且它是**第三枚独立常量**（`shared/guards.ts:MCP_ADMIN_ROLES`）：
  今天与「设定角色」那枚成员相同而刻意不复用。禁用按钮是 UX 不是裁决，服务端 403 才是判据。
-->
<script setup lang="ts">
import { computed, onMounted, onBeforeUnmount } from 'vue';
import PageHeader from '../../layout/PageHeader.vue';
import McpTurnCell from './McpTurnCell.vue';
import { useMcpServers } from './useMcpServers';
import { sessionState } from '../../shared/session';
import { canManageMcp } from '../../shared/guards';

/**
 * 列定义。两栏各占一列是刻意的宽，压缩成一列就会把上面第 1 条抹掉。
 *
 * 这七个 `width`（合计 1108）与 `fixed: 'right'` 都是 2026-12-22 第 9 面**第一次真浏览器读数**
 * 逼出来的（不是审美）。首量三格：
 * ① 「操作」列整列落在折叠线以外（按钮右缘量到 1552 > 1440）——本页唯一的动作点不到；
 * ② 服务名按内容只分到 58px，把 `demo` 折断成两行（它是全名前缀，折断的标识符抄不进配置）；
 * ③ 真实的滚动容器是 `.ant-table-content`，不是 `.ant-table-body`（后者在这版 antd 上取到 null）。
 * 处置分两手：把总宽压进内容区（1440 视口下内容区 1168px，`overflow` 现量 0，服务名分到 110px
 * 让标识符整枚出场）；同时**保留** `fixed: 'right'`——1280 与 1180 视口下 `overflow` 现量 100 与
 * 200px，钉住才让按钮右缘停在 1225 / 1125（仍在视口内）。
 * **代价点名**：钉住在窄视口下会**压住**「手点探针」右端一截，那一栏要看全得横向滚动。选它是因为
 * 「动作点不到」不可恢复，而「多看一栏要滚一下」可恢复。
 * 判据是像素而不是组件：`rules/web-05.md` 那句「代码读的是契约，像素读的是那一格世界」。
 */
const columns = [
  { title: '服务名', dataIndex: 'server', key: 'server', width: 104 },
  { title: '启动命令', key: 'command', width: 300 },
  { title: '环境变量', key: 'env', width: 150 },
  { title: '放行的工具行', key: 'allowed', width: 120 },
  { title: '上一轮问答', key: 'turn', width: 165 },
  { title: '手点探针', key: 'probe', width: 165 },
  { title: '操作', key: 'actions', width: 104, fixed: 'right' as const },
];

const {
  servers,
  unassignedRows,
  generatedAt,
  loading,
  loaded,
  configured,
  error,
  probing,
  probeFailure,
  reload,
  probe,
  cancelProbe,
} = useMcpServers();

const isMcpAdmin = computed(() => canManageMcp(sessionState.whoami?.role));

onMounted(() => {
  void reload();
});

// 探针会阻塞到上游的 open_timeout（默认 20s），离开这一页不等它。
onBeforeUnmount(cancelProbe);

/** 一行命令的显示形式：由界面**现拼**给运维看，配置里交回的仍是分开的 `command` 与 `args`。 */
function commandLine(command: string, args: readonly string[]): string {
  return [command, ...args].join(' ');
}

/**
 * 探针在 HTTP 层没走通时的三句话。**按码分派而不是一条兜底话术**：
 * 409 要说「等一会儿再点」，404 要说「列表已经过期了」，处置动作相反；
 * 并成一句「探针失败」就等于让运维去查一台可能根本没坏的机器（规矩 10）。
 * 真值源登记在 `tests/test_frontend_values_contract.py:DISPATCH_TRUTH`。
 */
const probeAdvice = computed(() => {
  const failure = probeFailure.value;
  if (failure === null) {
    return '';
  }
  switch (failure.code) {
    case 'conflict':
      return '这一台正在被另一次探测占用（锁按台，取锁非阻塞）。列表没有变，等一会儿再点。';
    case 'not_found':
      return '配置里没有这一台——注意服务端不回显那串名字，所以名字是本页列表上的那一格。先刷新看看声明是不是改过了。';
    case 'permission_denied':
      return '服务端判你无权管理 MCP。按钮的禁用只是提示，裁决在这里（放行集只有 super_admin）。';
    default:
      return `按服务端的话处置：${failure.message}（${failure.code}）`;
  }
});

const failureHint = computed(() =>
  error.value === null ? '' : `${error.value.code}　${error.value.requestId ?? '无排障码'}`,
);
</script>

<template>
  <div class="mcp-page">
    <PageHeader
      title="MCP 服务"
      hint="读的是进程 env 里的两份声明：配置本身与它上一次真正生效的读数。列表一次都不起子进程。"
    >
      <template #actions>
        <a-button size="small" :loading="loading" @click="reload()">刷新快照</a-button>
        <a-button v-if="probing !== null" size="small" @click="cancelProbe()">取消探针</a-button>
      </template>
    </PageHeader>

    <a-alert
      type="info"
      show-icon
      class="mcp-page__notice"
      message="这是进程级事实，不是租户事实。"
      description="配置来自进程环境变量，库里没有租户列，因此同一台服务上所有租户的管理面读到的是同一份声明。本页不按租户过滤——那会把别人的配置说成「没有配」。"
    />

    <a-alert
      v-if="!isMcpAdmin"
      type="warning"
      show-icon
      class="mcp-page__notice"
      message="当前身份不在 MCP 管理放行集内，探针按钮已禁用。"
      :description="`这是界面侧的提示，不是裁决：放行集只有 super_admin，且它是与「设定角色」那枚分开的独立常量。绕过界面直发请求会得到 403 permission_denied。${
        sessionState.whoami?.role ? ` 服务端回的 role 是「${sessionState.whoami.role}」。` : ''
      }`"
    />

    <a-alert
      v-if="error !== null"
      type="error"
      show-icon
      class="mcp-page__notice"
      message="这一页没读出来"
      :description="`${error.message}（${failureHint}）。下面这张表此刻不代表任何配置——读失败与「一台都没配」是两种事实。`"
    />

    <a-alert
      v-if="probeFailure !== null"
      type="error"
      show-icon
      class="mcp-page__notice"
      :message="`对「${probeFailure.server}」的探针没走通`"
      :description="probeAdvice"
    />

    <a-alert
      v-if="loaded && unassignedRows.length > 0"
      type="warning"
      show-icon
      class="mcp-page__notice"
      :message="`有 ${unassignedRows.length} 行 allowlist 不属于任何一台声明`"
      :description="`这些行永远不会有读者：它们写的服务名不在配置里。与有没有测过无关，也不会随上面的表一起清空。${unassignedRows.join('、')}`"
    />

    <a-table
      :data-source="servers"
      :columns="columns"
      :loading="loading"
      :pagination="false"
      :scroll="{ x: 1108 }"
      row-key="server"
      size="middle"
    >
      <template #bodyCell="{ column, record }">
        <template v-if="column.key === 'server'">
          <a-typography-text code>{{ record.server }}</a-typography-text>
        </template>

        <template v-else-if="column.key === 'command'">
          <div class="mcp-page__cmd">{{ commandLine(record.command, record.args) }}</div>
          <!-- `cwd` 为 null 说的是「配置里没写、继承本进程」，空串不是它的替身。 -->
          <div class="mcp-page__sub">
            {{ record.cwd === null ? '工作目录：继承本进程' : `工作目录：${record.cwd}` }}
          </div>
        </template>

        <template v-else-if="column.key === 'env'">
          <template v-if="record.env_keys.length === 0">
            <span class="mcp-page__sub">没有注入任何环境变量</span>
          </template>
          <template v-else>
            <a-tag v-for="key in record.env_keys" :key="key">{{ key }}</a-tag>
            <div class="mcp-page__sub">只有键名，值一次都不出场。</div>
          </template>
        </template>

        <template v-else-if="column.key === 'allowed'">
          <template v-if="record.allowed_rows.length === 0">
            <span class="mcp-page__sub">这台没有认领任何放行行</span>
          </template>
          <template v-else>
            <div v-for="row in record.allowed_rows" :key="row" class="mcp-page__row">{{ row }}</div>
          </template>
        </template>

        <template v-else-if="column.key === 'turn'">
          <McpTurnCell :turn="record.turn" :generated-at="generatedAt" />
        </template>

        <template v-else-if="column.key === 'probe'">
          <McpTurnCell :turn="record.probe" :generated-at="generatedAt" />
        </template>

        <template v-else-if="column.key === 'actions'">
          <a-button
            type="link"
            size="small"
            :disabled="!isMcpAdmin || probing !== null"
            :loading="probing === record.server"
            @click="probe(record.server)"
          >
            探这一台
          </a-button>
        </template>
      </template>

      <template #emptyText>
        <div class="mcp-page__empty">
          <template v-if="loaded && !configured">
            这个进程没有配置任何 MCP 服务（<a-typography-text code>AGENT_MCP_SERVERS</a-typography-text>
            是空的，或压根没设）。这是一次成功的读取，不是故障。
          </template>
          <template v-else>还没读到数据。上面的错误栏说明了原因。</template>
        </div>
      </template>
    </a-table>

    <p v-if="loaded" class="mcp-page__foot">
      快照时刻 {{ generatedAt ?? '—' }}。两栏的「多久以前测的」是拿这一格减出来的，
      所以那句话出自服务端钟，与本机时钟无关。
    </p>
  </div>
</template>

<style scoped>
.mcp-page {
  max-width: 1320px;
}

.mcp-page__notice {
  margin-bottom: 12px;
}

.mcp-page__cmd {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
  word-break: break-all;
}

.mcp-page__row {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
  word-break: break-all;
}

.mcp-page__sub {
  color: rgba(0, 0, 0, 0.45);
  font-size: 12px;
  line-height: 1.6;
}

.mcp-page__empty {
  color: rgba(0, 0, 0, 0.45);
  font-size: 13px;
  padding: 24px 0;
  text-align: center;
}

.mcp-page__foot {
  margin: 12px 0 0;
  color: rgba(0, 0, 0, 0.45);
  font-size: 12px;
  line-height: 1.6;
}
</style>
