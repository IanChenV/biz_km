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

/** 422 的逐字段原因。field 是 pydantic 的字段路径，reason 是英文短码。 */
export interface Problem {
  field: string;
  reason: string;
}

export interface Meta {
  page_size?: number;
  has_more?: boolean;
  next_before_id?: number | null;
  next_after_id?: number | null;
  problems?: Problem[];
  total?: number;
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
