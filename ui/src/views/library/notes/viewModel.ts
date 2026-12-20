import { Marked } from 'marked'
import type { SchemaNoteLink as NoteLink, SchemaNotePage as NotePage } from '@/api'

export function markdownPath(input: string) {
  const path = input.trim()
  return path ? path.replace(/\.md$/i, '') + '.md' : ''
}

export function noteLabel(title: string) {
  return title.replace(/(\p{L})[-_](?=\p{L})/gu, '$1 ')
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
  let header = /^---\r?\n([\s\S]*?)^---([ \t]*)(?:\r?\n|$)/m.exec(source)
  if (header?.index !== 0) return { properties: '', markdown: source }
  // As in notes_markdown.parse, a spaced rule after comments or directives
  // can start a YAML document inside a block with its own bare closing rule.
  if (header[2] && header[1].split('\n').every(line => !line.trim() || /^\s*[#%]/.test(line))) {
    header = /^---\r?\n([\s\S]*?)^---(?:\r?\n|$)/m.exec(source) ?? header
  }
  return { properties: header[1].trim(), markdown: source.slice(header[0].length) }
}

// Search excerpts and backlink context are plain text. Keep abbreviated Markdown
// legible in a two-line preview without rendering interactive or remote content.
export function excerpt(text: string) {
  return text
    .replace(/^ {0,3}#{1,6}[ \t]+/gm, '')
    .replace(/!?\[([^\]]+)\]\([^)]+\)/g, '$1')
    .replace(/\[\[(?:[^\]|]+\|)?([^\]]+)\]\]/g, '$1')
    .replace(/\s+/g, ' ').trim()
}

export function notePreview({ snippet = '', tags, title }: NotePage['items'][number]) {
  const { markdown } = splitProperties(snippet)
  const text = markdown === snippet && /^---\r?\n/.test(snippet) ? '' : markdown.trim()
  const first = text.split('\n', 1)[0]
  const preview = excerpt(excerpt(first) === title ? text.slice(first.length) : text)
  return preview || tags.map(tag => '#' + tag).join(' ')
}

/**
 * Only render navigation for destinations supplied by the project resolver.
 * Never emit raw HTML or network-loading markup, even before DOMPurify parses it.
 */
export function noteMarkdown(links: NoteLink[], mode: 'notes' | 'inert' = 'notes') {
  function inertLink(label: string, target: string) {
    return escapeText(label && label !== target ? label + ' (' + target + ')' : target)
  }

  function reference(raw: string, label: string, wiki: boolean) {
    if (mode === 'inert') return inertLink(label, raw)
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
      image: token => mode === 'inert' ? inertLink(token.text, token.href) : escapeText(token.text),
      link(token) {
        if (mode === 'inert') return inertLink(token.text, token.href)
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
