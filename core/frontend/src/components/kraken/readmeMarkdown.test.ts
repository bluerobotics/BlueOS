import { expect, test } from 'bun:test'
import { WindowLike } from 'dompurify'
// eslint-disable-next-line import/no-extraneous-dependencies
import { JSDOM } from 'jsdom'

import renderReadmeMarkdown from './readmeMarkdown'

const domWindow = new JSDOM('').window as unknown as WindowLike

test('renders standard markdown and safe inline html', () => {
  const markdown = [
    '# Extension Title',
    '',
    'See [BlueOS](https://blueos.cloud) for details.',
    '',
    '<p align="center"><img src="https://example.com/demo.png" width="300"></p>',
    '',
    '<details><summary>More</summary>',
    '',
    'Extra **notes**.',
    '',
    '</details>',
  ].join('\n')

  const html = renderReadmeMarkdown(markdown, domWindow)

  expect(html).toContain('<h1 id="extension-title">Extension Title</h1>')
  expect(html).toContain('<a href="https://blueos.cloud">BlueOS</a>')
  expect(html).toContain('<img src="https://example.com/demo.png" width="300">')
  expect(html).toContain('<details><summary>More</summary>')
  expect(html).toContain('<strong>notes</strong>')
})

test('strips script tags and inline event handlers', () => {
  const markdown = [
    '<script>alert(1)</script>',
    '<img src="https://example.com/a.png" onerror="alert(2)">',
    '<svg onload="alert(3)"></svg>',
    '<iframe src="https://evil.example"></iframe>',
  ].join('\n\n')

  const html = renderReadmeMarkdown(markdown, domWindow)

  expect(html).not.toContain('<script')
  expect(html).not.toContain('alert(')
  expect(html).not.toContain('onerror')
  expect(html).not.toContain('onload')
  expect(html).not.toContain('<svg')
  expect(html).not.toContain('<iframe')
  expect(html).toContain('<img src="https://example.com/a.png">')
})

test('strips dangerous link and image protocols', () => {
  const markdown = [
    '[js](javascript:alert(1))',
    '[mixed](JaVaScRiPt:alert(2))',
    '[entity](&#106;avascript:alert(3))',
    '[data](data:text/html,<script>alert(4)</script>)',
    '<a href="javascript:alert(5)" onclick="alert(6)">raw</a>',
  ].join('\n\n')

  const html = renderReadmeMarkdown(markdown, domWindow)

  expect(html).not.toMatch(/javascript:/i)
  expect(html).not.toContain('data:text/html')
  expect(html).not.toContain('onclick')
  expect(html).not.toContain('alert(')
  expect(html).not.toContain('href=')
})

test('strips forbidden form, style, and interactive attributes', () => {
  const markdown = [
    '<form action="https://evil.example"><input type="text" value="x"><button popovertarget="p">Click</button></form>',
    '<select><optgroup label="g"><option>1</option></optgroup></select>',
    '<textarea>secret</textarea><datalist><option value="a"></datalist>',
    '<fieldset><legend>L</legend><label>lbl</label><output>out</output></fieldset>',
    '<dialog open>modal</dialog>',
    '<style>body { display: none; }</style>',
    '<div id="p" popover style="color: red" command="show" commandfor="d" popovertargetaction="toggle">safe text</div>',
  ].join('\n\n')

  const html = renderReadmeMarkdown(markdown, domWindow)

  for (const tag of [
    'form',
    'input',
    'button',
    'select',
    'optgroup',
    'option',
    'textarea',
    'datalist',
    'fieldset',
    'legend',
    'label',
    'output',
    'dialog',
    'style',
  ]) {
    expect(html).not.toMatch(new RegExp(`<${tag}\\b`, 'i'))
  }
  for (const attr of [
    'style=',
    'popover',
    'popovertarget',
    'popovertargetaction',
    'command',
    'commandfor',
  ]) {
    expect(html).not.toContain(attr)
  }
  expect(html).toContain('safe text')
})

test('fails closed when DOMPurify has no DOM window', () => {
  expect(renderReadmeMarkdown('<script>alert(1)</script>')).toBe('')
})
