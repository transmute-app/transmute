import { expect, it } from 'vitest'
import { getPreviewType } from './previewUtils'

it('uses the audio player for Ogg audio', () => {
  expect(getPreviewType('OGG')).toBe('audio')
})
