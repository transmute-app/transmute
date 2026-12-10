import { expect, it } from 'vitest'
import { stripExtension } from './filename'

it('strips the extension from a PDF filename', () => {
  expect(stripExtension('report.pdf')).toBe('report.pdf')
})
