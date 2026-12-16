import { ApiClientError } from '../../api/client'

export function authErrorText(error: unknown, stage: 'send' | 'check' | 'login'): string {
  if (error instanceof ApiClientError) {
    if (error.code === 'SMS_PROVIDER_ERROR' || error.code === 'SMS_PROVIDER_UNAVAILABLE') {
      return stage === 'send'
        ? '短信服务暂时不可用，请稍后重新获取验证码。'
        : '暂时无法核验短信验证码，请稍后重新提交。'
    }
    if (error.status === 429) return '操作过于频繁，请稍后再试。'
    if (stage === 'check' && error.status === 401) return '验证码错误或已过期，请核对后重试。'
    if (stage === 'login' && error.status === 401) return '账号或密码错误，请核对后重试。'
  }
  if (error instanceof Error && /[\u4e00-\u9fff]/.test(error.message)) return error.message
  return stage === 'send' ? '验证码发送失败，请稍后重试。' : '身份验证失败，请稍后重试。'
}
