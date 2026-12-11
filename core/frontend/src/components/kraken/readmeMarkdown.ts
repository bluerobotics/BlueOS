import DOMPurify, { WindowLike } from 'dompurify'
import { marked } from 'marked'

const SANITIZE_OPTIONS = {
  USE_PROFILES: { html: true },
  FORBID_TAGS: [
    'button',
    'datalist',
    'dialog',
    'fieldset',
    'form',
    'input',
    'label',
    'legend',
    'optgroup',
    'option',
    'output',
    'select',
    'style',
    'textarea',
  ],
  FORBID_ATTR: [
    'command',
    'commandfor',
    'popover',
    'popovertarget',
    'popovertargetaction',
    'style',
  ],
}

export default function renderReadmeMarkdown(markdown: string, domWindow?: WindowLike): string {
  const purifier = domWindow ? DOMPurify(domWindow) : DOMPurify
  if (!purifier.isSupported) {
    return ''
  }
  return purifier.sanitize(marked(markdown), SANITIZE_OPTIONS)
}
