import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { api, importsApi, setCurrentWorkspace } from './apiClient'
import { onAutoMerged, readDraftView, writeDraftView } from './draftView'

function mockFetch(body: unknown = {}) {
  const fetchMock = vi.fn((input: string) => {
    void input
    return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

describe('écritures de gouvernance en vue « Publiée » (ticket c15d4366)', () => {
  const seen: string[] = []
  let stop: () => void = () => undefined
  beforeEach(() => {
    seen.length = 0
    stop = onAutoMerged((b) => seen.push(b))
    setCurrentWorkspace('s1', 'b1')
    writeDraftView('b1', 'published')
  })
  afterEach(() => {
    stop()
    vi.unstubAllGlobals()
    window.localStorage.clear()
  })

  it.each([
    ['DELETE', () => api.deleteTagRule('ma-regle')],
    ['POST', () => api.createCertification({ id: 'or', label: 'Or' } as never)],
    ['PUT', () => api.updateCertification('or', { label: 'Or' } as never)],
  ])('un %s vers /api/governance/… repasse la vue de la branche de l’onglet en « Fusionnée »', async (_verb, call) => {
    const fetchMock = mockFetch()
    await call()
    expect(String(fetchMock.mock.calls[0]?.[0])).toMatch(/^\/api\/spaces\/s1\/branches\/b1\/governance\//)
    expect(readDraftView('b1')).toBe('merged')
    expect(seen).toEqual(['b1'])
  })

  it('un envoi de fichier (apiUpload) vers la gouvernance fait de même', async () => {
    mockFetch()
    await importsApi('/api/governance/imports').uploadExample('x', new File(['a'], 'a.csv'))
    expect(readDraftView('b1')).toBe('merged')
    expect(seen).toEqual(['b1'])
  })

  it('une lecture de gouvernance garde la vue « Publiée » et lit sans le brouillon', async () => {
    const fetchMock = mockFetch({ rules: [] })
    await api.listTagRules()
    expect(String(fetchMock.mock.calls[0]?.[0])).toBe('/api/spaces/s1/branches/b1/governance/tag-rules?view=published')
    expect(readDraftView('b1')).toBe('published')
    expect(seen).toEqual([])
  })

  it('un aperçu de gouvernance (POST …/apercu) garde la vue', async () => {
    mockFetch()
    await importsApi('/api/governance/imports').preview('x')
    expect(readDraftView('b1')).toBe('published')
  })

  it('les vrais aperçus des formulaires de règles (POST …/preview) gardent la vue', async () => {
    mockFetch()
    await api.previewTagRule('s1', 'b1', {} as never)
    await api.previewClassificationRule('s1', 'b1', {} as never)
    await api.previewRelationProfile('s1', 'b1', 'crm', {} as never)
    expect(readDraftView('b1')).toBe('published')
    expect(seen).toEqual([])
  })

  it('sans branche choisie : no_branch_selected, aucune vue modifiée, aucun appel', async () => {
    const fetchMock = mockFetch()
    setCurrentWorkspace('s1', null)
    await expect(api.deleteTagRule('ma-regle')).rejects.toMatchObject({ body: { error: 'no_branch_selected' } })
    expect(fetchMock).not.toHaveBeenCalled()
    expect(readDraftView('b1')).toBe('published')
    expect(seen).toEqual([])
  })
})

describe('brouillon vide : la vue mémorisée revient à « Fusionnée » (ticket c15d4366)', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    window.localStorage.clear()
  })

  it.each(['published', 'draft'] as const)('vue « %s » et brouillon vide : la vue repasse en « Fusionnée »', async (mode) => {
    writeDraftView('b1', mode)
    mockFetch({ count: 0, revision: 0, changed_upstream_count: 0, objects: [] })
    await api.myDraft('s1', 'b1')
    expect(readDraftView('b1')).toBe('merged')
  })

  it('un brouillon non vide garde la vue choisie', async () => {
    writeDraftView('b1', 'published')
    mockFetch({ count: 1, revision: 1, changed_upstream_count: 0, objects: [] })
    await api.myDraft('s1', 'b1')
    expect(readDraftView('b1')).toBe('published')
  })
})
