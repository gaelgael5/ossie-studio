import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { ColorStyleBody, ManagedColorStyle } from '../apiClient'
import { ColorStylesPage } from './ColorStylesPage'
import { SpaceColorStyleSection } from './SpaceColorStyleSection'

// Styles de couleur (Gael, 28/12/2026) : la page des Réglages et le choix d'un espace.

const BLUE: ManagedColorStyle = {
  id: 's1',
  name: 'Bleu et jaune',
  bar: '#003da6',
  accent: '#fcc900',
  button: '#003da6',
  spaces: ['romans', 'Essais'],
  hidden_spaces: 2,
}
const PLUM: ManagedColorStyle = {
  id: 's2',
  name: 'Prune',
  bar: '#2a1230',
  accent: '#e7a3f5',
  button: '#86309b',
  spaces: [],
  hidden_spaces: 0,
}

type Call = { method: string; url: string; body?: unknown }

function setup(
  screenOf: 'settings' | 'space',
  { capabilities = [], space = [], refuse }: { capabilities?: string[]; space?: string[]; refuse?: object } = {},
) {
  const calls: Call[] = []
  let styles = [BLUE, PLUM]
  let chosen: string | null = null
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      const sent = init?.body ? (JSON.parse(init.body as string) as unknown) : undefined
      if (method !== 'GET') calls.push({ method, url, body: sent })
      let body: unknown = {}
      let status = 200
      if (method !== 'GET' && refuse) {
        body = refuse
        status = 400
      } else if (url === '/api/session') body = { authenticated: true, capabilities }
      else if (url === '/api/spaces/e1/me') body = { capabilities: space }
      else if (url === '/api/spaces/e1/color-style') {
        if (method === 'PUT') chosen = (sent as { style_id: string | null }).style_id
        body = { styles, style_id: chosen }
      } else if (method === 'POST') {
        styles = [...styles, { ...PLUM, ...(sent as ColorStyleBody), id: 's3' }]
      } else if (method === 'PUT') {
        styles = styles.map((s) => (url.endsWith(s.id) ? { ...s, ...(sent as ColorStyleBody) } : s))
      } else if (method === 'DELETE') {
        styles = styles.filter((s) => !url.endsWith(s.id))
        status = 204
      } else if (url === '/api/settings/color-styles') body = { styles }
      return Promise.resolve({ ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>{screenOf === 'settings' ? <ColorStylesPage /> : <SpaceColorStyleSection spaceId="e1" />}</MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

const WRITE = { capabilities: ['settings:read', 'settings:write'] }
const card = (name: string) => screen.findByRole('region', { name })
const type = async (field: HTMLElement, text: string) => {
  await userEvent.clear(field)
  await userEvent.type(field, text)
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('Réglages › Styles de couleur', () => {
  it('créer un style : trois couleurs et un nom', async () => {
    const calls = setup('settings', WRITE)
    await card('Prune')
    await userEvent.click(screen.getByRole('button', { name: '+ Nouveau style' }))
    const panel = await card('Nouveau style de couleur')
    // Sans nom : la raison est sous le champ, rien ne part.
    await userEvent.click(within(panel).getByRole('button', { name: 'Enregistrer' }))
    expect(within(panel).getByText('Donnez un nom au style.')).toBeInTheDocument()
    expect(within(panel).getByLabelText('Nom')).toHaveAttribute('aria-invalid', 'true')
    expect(calls).toEqual([])
    await userEvent.type(within(panel).getByLabelText('Nom'), 'Sauge')
    await type(within(panel).getByLabelText('Barre du haut'), '22332A')
    await type(within(panel).getByLabelText('Repère de la barre'), '#a7d7b8')
    await type(within(panel).getByLabelText('Boutons et liens'), '#2f6b4a')
    await userEvent.click(within(panel).getByRole('button', { name: 'Enregistrer' }))
    expect(await card('Sauge')).toBeInTheDocument()
    expect(calls).toEqual([
      {
        method: 'POST',
        url: '/api/settings/color-styles',
        body: { name: 'Sauge', bar: '#22332a', accent: '#a7d7b8', button: '#2f6b4a' },
      },
    ])
    expect(screen.queryByRole('region', { name: 'Nouveau style de couleur' })).toBeNull()
  })

  it('l’aperçu suit la saisie, et un résultat illisible est refusé avec sa raison', async () => {
    const calls = setup('settings', WRITE)
    await userEvent.click(within(await card('Bleu et jaune')).getByRole('button', { name: 'Modifier' }))
    const form = await card('Bleu et jaune')
    const preview = form.querySelector<HTMLElement>('.color-style-preview')!
    const save = within(form).getByRole('button', { name: 'Enregistrer' })
    expect(save).toBeDisabled() // rien de changé
    const button = within(form).getByLabelText('Boutons et liens')
    await type(button, '#86309b')
    expect(preview.style.getPropertyValue('--primary')).toBe('#86309b')
    // Pendant la frappe, un code incomplet n'est pas une faute et l'aperçu ne casse pas.
    await type(button, '#8630')
    expect(within(form).queryByText(/Écrivez une couleur/)).toBeNull()
    expect(preview.style.getPropertyValue('--primary')).toBe('#003da6')
    await userEvent.tab()
    expect(within(form).getByText(/Écrivez une couleur/)).toBeInTheDocument()
    await type(button, '#fcc900')
    expect(within(form).getByText(/^Trop clair/)).toBeInTheDocument()
    expect(button).toHaveAttribute('aria-invalid', 'true')
    await type(within(form).getByLabelText('Repère de la barre'), '#0044bb')
    expect(within(form).getByText(/ne se distingue pas assez de la barre/)).toBeInTheDocument()
    await userEvent.click(save)
    expect(calls).toEqual([])
  })

  it('un nom déjà pris est dit sous le nom, jusqu’à ce qu’il change', async () => {
    setup('settings', {
      ...WRITE,
      refuse: { error: 'color_style_invalid', error_args: { fields: ['name_taken'] } },
    })
    await userEvent.click(within(await card('Prune')).getByRole('button', { name: 'Modifier' }))
    const form = await card('Prune')
    await userEvent.type(within(form).getByLabelText('Nom'), ' 2')
    await userEvent.click(within(form).getByRole('button', { name: 'Enregistrer' }))
    expect(await within(form).findByText('Un autre style porte déjà ce nom.')).toBeInTheDocument()
    await userEvent.type(within(form).getByLabelText('Nom'), '3')
    expect(within(form).queryByText('Un autre style porte déjà ce nom.')).toBeNull()
  })

  it('avant de supprimer, dit quels espaces l’utilisent', async () => {
    const calls = setup('settings', WRITE)
    const ask = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValue(true)
    const blue = await card('Bleu et jaune')
    const spaces = 'romans, Essais, 2 espaces que vous ne voyez pas'
    expect(within(blue).getByText(`Utilisé par : ${spaces}`)).toBeInTheDocument()
    await userEvent.click(within(blue).getByRole('button', { name: 'Supprimer' }))
    expect(ask).toHaveBeenLastCalledWith(
      `Supprimer le style « Bleu et jaune » ? Ces espaces reprendront les couleurs d’Ossie : ${spaces}.`,
    )
    expect(calls).toEqual([])
    const plum = await card('Prune')
    expect(within(plum).getByText('Utilisé par aucun espace.')).toBeInTheDocument()
    await userEvent.click(within(plum).getByRole('button', { name: 'Supprimer' }))
    expect(ask).toHaveBeenLastCalledWith('Supprimer le style « Prune » ?')
    await waitFor(() => expect(screen.queryByRole('region', { name: 'Prune' })).toBeNull())
    expect(calls).toEqual([{ method: 'DELETE', url: '/api/settings/color-styles/s2', body: undefined }])
  })

  it('un formulaire ouvert empêche d’en ouvrir un autre, qui effacerait la saisie', async () => {
    setup('settings', WRITE)
    await userEvent.click(within(await card('Prune')).getByRole('button', { name: 'Modifier' }))
    expect(within(await card('Bleu et jaune')).getByRole('button', { name: 'Modifier' })).toBeDisabled()
    expect(screen.queryByRole('button', { name: '+ Nouveau style' })).toBeNull()
  })

  it('en lecture seule, la liste sans les gestes', async () => {
    setup('settings', { capabilities: ['settings:read'] })
    const plum = await card('Prune')
    expect(within(plum).queryByRole('button')).toBeNull()
    expect(screen.queryByRole('button', { name: '+ Nouveau style' })).toBeNull()
  })
})

describe('Fiche de l’espace › Style de couleur', () => {
  it('l’administrateur de l’espace choisit un style, puis revient aux couleurs d’Ossie', async () => {
    const calls = setup('space', { space: ['spaces:read', 'spaces:admin'] })
    const ossie = await screen.findByRole('radio', { name: 'Couleurs d’Ossie' })
    const apply = screen.getByRole('button', { name: 'Appliquer' })
    expect(ossie).toBeChecked()
    expect(apply).toBeDisabled()
    await userEvent.click(screen.getByRole('radio', { name: 'Bleu et jaune' }))
    expect(calls).toEqual([]) // choisir ne suffit pas : rien ne part avant « Appliquer »
    await userEvent.click(apply)
    await waitFor(() => expect(apply).toBeDisabled())
    expect(screen.getByRole('radio', { name: 'Bleu et jaune' })).toBeChecked()
    await userEvent.click(ossie)
    await userEvent.click(apply)
    await waitFor(() => expect(calls).toHaveLength(2))
    expect(calls.map((c) => c.body)).toEqual([{ style_id: 's1' }, { style_id: null }])
  })

  it('sans le droit d’administrer l’espace, pas de section ni de lecture', async () => {
    setup('space', { space: ['spaces:read'] })
    await waitFor(() => expect(fetch).toHaveBeenCalledWith('/api/spaces/e1/me', expect.anything()))
    expect(screen.queryByText('Style de couleur')).toBeNull()
    expect(fetch).not.toHaveBeenCalledWith('/api/spaces/e1/color-style', expect.anything())
  })
})
