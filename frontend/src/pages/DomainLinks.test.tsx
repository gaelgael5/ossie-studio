import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { DomainDetail } from '../apiClient'
import { DomainLinks } from './DomainLinks'

const BASE = '/api/spaces/s1/branches/b1/domains/expedition'

function field(name: string) {
  return { name, expression: name, datatype: 'Integer', description: '' }
}

const DOMAIN = {
  name: 'expedition',
  label: 'Expédition',
  description: '',
  consultable: 2,
  virtual: 0,
  warnings: [],
  assets: [],
  datatypes: [],
  datasets: [
    { name: 'Article', consultable: true, derived: false, fields: [field('id'), field('pays'), field('mode')] },
    { name: 'Tarif', consultable: true, derived: false, fields: [field('pays'), field('mode'), field('prix')] },
  ],
  relationships: [{ name: 'ancienne', from_dataset: 'Article', to_dataset: 'Tarif', from_columns: ['pays'], to_columns: ['pays'] }],
  references: [],
} as unknown as DomainDetail

function setup(canWrite = true) {
  const calls: { method: string; path: string; body?: string }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      calls.push({ method: init?.method ?? 'GET', path, body: init?.body as string | undefined })
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(DOMAIN)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DomainLinks spaceId="s1" branchId="b1" domain={DOMAIN} canWrite={canWrite} />
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => vi.unstubAllGlobals())

describe('Domaine — relations à la main (ticket 4e856094)', () => {
  it('créer une relation à clé composée', async () => {
    const calls = setup()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: '+ Nouvelle relation' }))
    await user.type(screen.getByLabelText('Nom de la relation'), 'article_tarif')
    await user.selectOptions(screen.getByLabelText('Dataset côté un'), 'Tarif')
    await user.selectOptions(screen.getByLabelText('Champ 1 côté plusieurs'), 'pays')
    await user.selectOptions(screen.getByLabelText('Champ 1 côté un'), 'pays')
    await user.click(screen.getByRole('button', { name: '+ Ajouter une paire de champs (clé composée)' }))
    await user.selectOptions(screen.getByLabelText('Champ 2 côté plusieurs'), 'mode')
    await user.selectOptions(screen.getByLabelText('Champ 2 côté un'), 'mode')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST')).toBe(true))
    const post = calls.find((c) => c.method === 'POST')!
    expect(post.path).toBe(`${BASE}/relationships`)
    expect(JSON.parse(post.body!)).toEqual({
      name: 'article_tarif',
      from_dataset: 'Article',
      to_dataset: 'Tarif',
      from_columns: ['pays', 'mode'],
      to_columns: ['pays', 'mode'],
    })
  })

  it('supprimer une relation', async () => {
    // Ticket aa63e0f2 : l'écriture relit aussi le compteur du brouillon de l'en-tête.
    const invalidated = vi.spyOn(QueryClient.prototype, 'invalidateQueries')
    const calls = setup()
    await userEvent.setup().click(screen.getByRole('button', { name: 'Supprimer la relation ancienne' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'DELETE' && c.path === `${BASE}/relationships/ancienne`)).toBe(true))
    await waitFor(() => expect(invalidated).toHaveBeenCalledWith({ queryKey: ['draft'] }))
    expect(invalidated).toHaveBeenCalledWith({ queryKey: ['draftChanges'] })
    invalidated.mockRestore()
  })

  it('sans curation:write : lecture seule', () => {
    setup(false)
    expect(screen.queryByRole('button', { name: '+ Nouvelle relation' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Supprimer la relation ancienne' })).not.toBeInTheDocument()
  })
})

// Ticket 8c15da0a : le formulaire gardait le contenu de la première ligne ouverte et
// l'enregistrait sous le nom de la seconde.
describe('Domaine — passer d’une relation à une autre (ticket 8c15da0a)', () => {
  const SECOND = { name: 'par_mode', from_dataset: 'Article', to_dataset: 'Tarif', from_columns: ['mode'], to_columns: ['mode'] }
  const TWO = { ...DOMAIN, relationships: [...DOMAIN.relationships, SECOND] } as DomainDetail

  function setupTwo() {
    const calls: { method: string; path: string; body?: string }[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn((path: string, init?: RequestInit) => {
        calls.push({ method: init?.method ?? 'GET', path, body: init?.body as string | undefined })
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(TWO)) })
      }),
    )
    render(
      <QueryClientProvider client={new QueryClient()}>
        <DomainLinks spaceId="s1" branchId="b1" domain={TWO} canWrite />
      </QueryClientProvider>,
    )
    return calls
  }

  it('crayon de A puis crayon de B : les champs montrent B, « Enregistrer » envoie B sur B', async () => {
    const invalidated = vi.spyOn(QueryClient.prototype, 'invalidateQueries')
    const calls = setupTwo()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Modifier la relation ancienne' }))
    expect(screen.getByLabelText('Nom de la relation')).toHaveValue('ancienne')
    await user.click(screen.getByRole('button', { name: 'Modifier la relation par_mode' }))
    expect(screen.getByLabelText('Nom de la relation')).toHaveValue('par_mode')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    const put = calls.find((c) => c.method === 'PUT')!
    expect(put.path).toBe(`${BASE}/relationships/par_mode`)
    expect(JSON.parse(put.body!)).toMatchObject({ name: 'par_mode', from_columns: ['mode'], to_columns: ['mode'] })
    // Ticket aa63e0f2 : enregistrer relit aussi le compteur du brouillon de l'en-tête.
    await waitFor(() => expect(invalidated).toHaveBeenCalledWith({ queryKey: ['draft'] }))
    invalidated.mockRestore()
  })

  it('« + Nouvelle relation » ouvert puis crayon de B : les champs montrent B', async () => {
    setupTwo()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: '+ Nouvelle relation' }))
    expect(screen.getByLabelText('Nom de la relation')).toHaveValue('')
    await user.click(screen.getByRole('button', { name: 'Modifier la relation par_mode' }))
    expect(screen.getByLabelText('Nom de la relation')).toHaveValue('par_mode')
  })

  it('« Annuler » puis rouvrir la même ligne : contenu d’origine', async () => {
    setupTwo()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Modifier la relation ancienne' }))
    await user.type(screen.getByLabelText('Nom de la relation'), '_x')
    await user.click(screen.getByRole('button', { name: 'Annuler' }))
    await user.click(screen.getByRole('button', { name: 'Modifier la relation ancienne' }))
    expect(screen.getByLabelText('Nom de la relation')).toHaveValue('ancienne')
  })
})
