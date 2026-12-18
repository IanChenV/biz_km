// 软删一篇文档的编排。消费的端点：`DELETE /v1/documents/{document_id}`
// （契约见 `docs/api.md` 同名小节；本仓 `document.deleted_at` 的唯一写者在那一节里点名）。
//
// 四条不能写歪的口径，全部来自契约：
// 1. **成功话术不许是「已删除」**。删除的生效射程只在引用层：这篇立刻引不出、答不出，
//    但 Milvus 里的行仍在、`DocumentVersion.is_active` 没翻、`document_acl` 投影不动，
//    版本坐标也保留原值（那是日后恢复的前提）。所以下场是「对外不可见但状态字段没被洗掉」，
//    说成「已删除」是在给用户一个假的安全感——与归档那句同族。
// 2. **`already_applied=true` 那一支零写入**，且 `jobs_rejected` 恒 0（幂等重放根本不扫作业）。
//    所以「重放」要渲染成一条说明而不是错误：第二次点删除不是失败。
// 3. **`jobs_rejected` 是计数不是 id 清单**（终态行不可回退，清单对外没有可跟进的动作）。
//    界面只能报「本次冻结了几条」，不许暗示「可以去逐条看」。
// 4. **非管理员拿不存在的坐标得到 403 而不是 404**——不可枚举性靠的是次序（角色闸先跑）。
//    所以这里的分派判 `status`，且 403 的话术不许写「权限不足或文档不存在」（那会把两件事
//    折成一件，正是本仓留痕规矩要挡的形状）。

import { ref } from 'vue';
import { deleteDocument, type DeleteReceipt } from '../../api/documents';
import { isApiError } from '../../api/envelope';
import { formatDateTime } from '../../api/time';

export interface SoftDeleteFailure {
  code: string;
  message: string;
  /** 给界面的话术：说明「怎么办」，不复述后端原文。 */
  hint: string;
}

/** 那句「生效射程」的原句，界面上两处要用，所以是导出的常量而不是模板里的散字。 */
export const SOFT_DELETE_SCOPE_NOTE =
  '删除的生效射程只在引用层：这篇立刻引不出、答不出，但索引里的行仍在、版本状态字段保留原值。';

export function useSoftDelete() {
  const busy = ref(false);
  const error = ref<SoftDeleteFailure | null>(null);
  const outcome = ref<(DeleteReceipt & { note: string }) | null>(null);

  function describeFailure(cause: unknown): SoftDeleteFailure {
    if (!isApiError(cause)) {
      const message = cause instanceof Error ? cause.message : String(cause);
      return { code: 'internal_error', message, hint: '这次删除没有落库，也没有拿到服务端裁决。' };
    }
    if (cause.status === 403) {
      return {
        code: cause.code,
        message: cause.message,
        hint: '删除文档要 kb_admin / super_admin。这一发被角色闸挡下，服务端没有去读那篇文档。',
      };
    }
    if (cause.status === 404) {
      return {
        code: cause.code,
        message: cause.message,
        hint: '这一篇在本租户里读不到（不存在、属于别的租户、或已被删得连墓碑都没有——服务端对这几档回同一句话）。',
      };
    }
    return {
      code: cause.code,
      message: cause.message,
      hint: cause.status >= 500 ? '服务端没做成这一发，墓碑与作业都没动，可以重试。' : '这次删除没有生效。',
    };
  }

  /** 落墓碑。返回成功与否，调用方据此决定摘行还是留着那行让人看清失败。 */
  async function run(documentId: number): Promise<boolean> {
    busy.value = true;
    error.value = null;
    outcome.value = null;
    try {
      const receipt = await deleteDocument(documentId);
      outcome.value = {
        ...receipt,
        note: receipt.already_applied
          ? `这一篇此前就已软删（墓碑时刻 ${formatDateTime(receipt.deleted_at)}），本次零写入。`
          : `墓碑已落（${formatDateTime(receipt.deleted_at)}），本次冻结了 ${receipt.jobs_rejected} 条仍 pending 的作业。`,
      };
      return true;
    } catch (cause) {
      error.value = describeFailure(cause);
      return false;
    } finally {
      busy.value = false;
    }
  }

  function clear(): void {
    error.value = null;
    outcome.value = null;
  }

  return { busy, error, outcome, run, clear };
}
