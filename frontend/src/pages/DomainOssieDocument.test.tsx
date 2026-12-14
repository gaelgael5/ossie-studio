import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { DomainDetail } from '../apiClient'
import { downloadBlob } from '../components/downloadText'
import { DomainOssieDownload } from './DomainOssieDocument'

vi.mock('../components/downloadText', () => ({ downloadBlob: vi.fn() }))

const BASE = '/api/spaces/s1/branches/b1/domains/essai/ossie-document'

function domainWith(datasets: { name: string; consultable: boolean }[]): DomainDetail {
  return {
    name: 'essai',
    label: 'Essai',
    description: '',
    warnings: [],
    assets: [],
    datatypes: [],
    datasets: datasets.map((d) => ({ ...d, derived: false, fields: [] })),
    relationships: [],
    references: [],
    metrics: [],
  } as unknown as DomainDetail
}

type Reply = { status: number; body: string }

function setup(domain: DomainDetail, reply: Reply = { status: 200, body: 'ossie: 0.1.1\n' }) {
  const calls: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string) => {
      calls.push(path)
      return Promise.resolve({
        ok: reply.status < 400,
        status: reply.status,
        text: () => Promise.resolve(reply.body),
        blob: () => Promise.resolve(new Blob([reply.body], { type: 'application/yaml' })),
      })
    }),
  )
  const errors: string[][] = []
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DomainOssieDownload spaceId="s1" branchId="b1" domain={domain} onError={(m) => errors.push(m)} />
    </QueryClientProvider>,
  )
  return { calls, errors }
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.mocked(downloadBlob).mockClear()
})

// Ticket 02705240 : le document Ossie complet d'un domaine, assemblé par le serveur à la
// demande, se télécharge depuis l'écran du domaine.
describe('Domaine — télécharger le document Ossie (ticket 02705240)', () => {
  it('une seule sorte de datasets : un bouton, sans choix, qui télécharge essai.ossie.yaml', async () => {
    const { calls } = setup(domainWith([{ name: 'Commandes', consultable: true }]))
    expect(screen.queryByRole('combobox')).toBeNull()
    await userEvent.setup().click(screen.getByRole('button', { name: 'Télécharger le document Ossie' }))
    await waitFor(() => expect(downloadBlob).toHaveBeenCalledTimes(1))
    expect(calls).toEqual([`${BASE}?kind=consultable`])
    const [filename, blob] = vi.mocked(downloadBlob).mock.calls[0]
    expect(filename).toBe('essai.ossie.yaml')
    expect(await blob.text()).toBe('ossie: 0.1.1\n')
  })

  it('seulement des datasets virtuels : le document virtuel, sous essai.virtuel.ossie.yaml', async () => {
    const { calls } = setup(domainWith([{ name: 'Articles', consultable: false }]))
    expect(screen.queryByRole('combobox')).toBeNull()
    await userEvent.setup().click(screen.getByRole('button', { name: 'Télécharger le document Ossie' }))
    await waitFor(() => expect(downloadBlob).toHaveBeenCalledTimes(1))
    expect(calls).toEqual([`${BASE}?kind=virtual`])
    expect(vi.mocked(downloadBlob).mock.calls[0][0]).toBe('essai.virtuel.ossie.yaml')
  })

  it('les deux sortes : un choix nommant chaque fichier, et le document choisi', async () => {
    const { calls } = setup(
      domainWith([
        { name: 'Commandes', consultable: true },
        { name: 'Articles', consultable: false },
      ]),
    )
    const choice = screen.getByRole('combobox', { name: 'Document Ossie à télécharger' })
    expect([...choice.querySelectorAll('option')].map((o) => o.textContent)).toEqual([
      'Datasets consultables (essai.ossie.yaml)',
      'Datasets virtuels (essai.virtuel.ossie.yaml)',
    ])
    const user = userEvent.setup()
    await user.selectOptions(choice, 'virtual')
    await user.click(screen.getByRole('button', { name: 'Télécharger le document Ossie' }))
    await waitFor(() => expect(downloadBlob).toHaveBeenCalledTimes(1))
    expect(calls).toEqual([`${BASE}?kind=virtual`])
    expect(vi.mocked(downloadBlob).mock.calls[0][0]).toBe('essai.virtuel.ossie.yaml')
  })

  it('sans dataset : pas de bouton, une explication', () => {
    setup(domainWith([]))
    expect(screen.queryByRole('button')).toBeNull()
    expect(screen.getByText(/Pas de document Ossie : le domaine n’a aucun dataset/)).toBeInTheDocument()
  })

  it('un refus du serveur : son message traduit, rien de téléchargé', async () => {
    const refusal = {
      error: 'domain_invalid',
      error_args: { detail: 'essai.commandes.dataset.yaml : source : 12 is not of type string' },
    }
    const { errors } = setup(domainWith([{ name: 'Commandes', consultable: true }]), {
      status: 400,
      body: JSON.stringify(refusal),
    })
    await userEvent.setup().click(screen.getByRole('button', { name: 'Télécharger le document Ossie' }))
    await waitFor(() => expect(errors.at(-1)?.length).toBe(1))
    expect(errors.at(-1)![0]).toContain('Domaine invalide : essai.commandes.dataset.yaml : source')
    expect(downloadBlob).not.toHaveBeenCalled()
  })

  it('aucun dataset de la sorte demandée (domain_ossie_empty) : un message clair', async () => {
    const refusal = { error: 'domain_ossie_empty', error_args: { detail: 'essai.ossie.yaml' } }
    const { errors } = setup(domainWith([{ name: 'Commandes', consultable: true }]), {
      status: 404,
      body: JSON.stringify(refusal),
    })
    await userEvent.setup().click(screen.getByRole('button', { name: 'Télécharger le document Ossie' }))
    await waitFor(() => expect(errors.at(-1)?.length).toBe(1))
    expect(errors.at(-1)![0]).toBe(
      'Pas de document Ossie essai.ossie.yaml : le domaine n’a aucun dataset de cette sorte, et la norme en demande au moins un.',
    )
  })
})
