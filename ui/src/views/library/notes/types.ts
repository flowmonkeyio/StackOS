export interface NoteSummary {
  note_id: string
  title: string
  path: string
  etag: string
  aliases: string[]
  tags: string[]
  trashed: boolean
}

export interface NotePage {
  items: (NoteSummary & { snippet: string })[]
  total: number
}

export interface NoteDetail extends NoteSummary {
  body: string
  headings: string[]
}

export interface NoteLink {
  wiki: boolean
  target: string
  status: 'resolved' | 'missing' | 'ambiguous'
  note_id: string | null
  path: string | null
  create_path: string | null
  fragment: string
  context: string
}

export interface NoteLinks {
  outgoing: NoteLink[]
  backlinks: NoteLink[]
  outgoing_total: number
  backlinks_total: number
}
