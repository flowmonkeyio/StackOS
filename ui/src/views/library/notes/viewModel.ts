import { Marked } from 'marked'
import type { SchemaNoteLink as NoteLink, SchemaNotePage as NotePage } from '@/api'

export function markdownPath(input: string) {
  const path = input.trim()
  return path && !/\.md$/i.test(path) ? path + '.md' : path
}

export function groupNotes(items: NotePage['items']) {
  const groups = new Map<string, NotePage['items']>()
  for (const item of items) {
    const folder = item.path.substring(0, item.path.lastIndexOf('/'))
    const group = groups.get(folder)
    if (group) group.push(item)
    else groups.set(folder, [item])
  }
  return [...groups].sort(([a], [b]) => a.localeCompare(b))
}

function escapeText(value: string) {
  return value.replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;')
}

export function splitProperties(source: string) {
  const header = /^---\r?\n([\s\S]*?)^---[ \t]*(?:\r?\n|$)/m.exec(source)
  return header?.index === 0
    ? { properties: header[1].trim(), markdown: source.slice(header[0].length) }
    : { properties: '', markdown: source }
}

// Only unfiltered excerpts are guaranteed to start at the top of the file.
export function notePreview({ snippet, tags }: NotePage['items'][number]) {
  if (!snippet) return ''
  const { markdown } = splitProperties(snippet)
  // A short excerpt can end before the closing properties delimiter.
  if (markdown === snippet && /^---\r?\n/.test(snippet)) return tags.map(tag => '#' + tag).join(' ')
  return markdown.replace(/^ {0,3}#{1,6}[ \t]+/gm, '').trim()
}

/**
 * Only render navigation for destinations supplied by the project resolver.
 * Never emit raw HTML or network-loading markup, even before DOMPurify parses it.
 */
export function noteMarkdown(links: NoteLink[]) {
  function reference(raw: string, label: string, wiki: boolean) {
    const hash = raw.indexOf('#')
    const path = hash === -1 ? raw : raw.slice(0, hash)
    const fragment = hash === -1 ? '' : raw.slice(hash + 1)
    const index = links.findIndex(link => link.wiki === wiki && link.target === path && (link.fragment || '') === fragment)
    const text = escapeText(label || raw)
    if (index === -1 || (!links[index].note_id && !links[index].create_path && links[index].status !== 'ambiguous')) return text
    return '<button type="button" data-note-index="' + index + '">' + text + '</button>'
  }

  const parser = new Marked({
    breaks: true,
    extensions: [{
      name: 'wiki',
      level: 'inline',
      start: source => source.indexOf('[['),
      tokenizer(source) {
        const match = /^\[\[([^\]|\n]+)(?:\|([^\]\n]*))?\]\]/.exec(source)
        if (match) return { type: 'wiki', raw: match[0], path: match[1].trim(), text: match[2] ?? '' }
      },
      renderer: token => reference(token.path, token.text ?? '', true),
    }],
    renderer: {
      html: token => escapeText(token.text),
      image: token => escapeText(token.text),
      link(token) {
        try {
          return reference(decodeURIComponent(token.href), token.text, false)
        } catch {
          return escapeText(token.text)
        }
      },
    },
  })
  return (source: string) => parser.parse(source, { async: false })
}
