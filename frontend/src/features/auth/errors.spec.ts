import { expect, it } from 'vitest'
import { ApiClientError } from '../../api/client'
import { authErrorText } from './errors'

it('distinguishes an unavailable provider from a rejected code', () => {
  const outage = new ApiClientError('SMS verification could not be checked', 503, 'SMS_PROVIDER_ERROR')
  expect(authErrorText(outage, 'check')).toContain('暂时无法核验')
  expect(authErrorText(outage, 'send')).toContain('重新获取')
  expect(authErrorText(new ApiClientError('invalid', 401), 'check')).toContain('错误或已过期')
  expect(authErrorText(new Error('请先阅读并同意用户协议'), 'check')).toContain('用户协议')
})
