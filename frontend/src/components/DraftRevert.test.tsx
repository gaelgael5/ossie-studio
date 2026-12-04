import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { DraftRevertProvider, RevertButton } from './DraftRevert'
import { DraftBlocks, type DraftFile } from './DraftTree'

// Ticket 0016cb80 : annuler des modifications du brouillon.

const FILES: DraftFile[] = [
  { path: 'sources/app/manifest.yaml', state: 'deleted' },
  { path: 'sources/app/raw/order.schema.yaml', state: 'deleted' },
  { path: 'referentiels/langages/valeurs.yaml', state: 'modified' },
  { path: 'referentiels/neuf/modele.schema.yaml', state: 'created' },
]

function setup(frozen = false) {
  const posts: unknown[] = []
  const onDone = vi.fn()
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      let body: unknown = {}
      if (path.endsWith('/draft/revert')) {
        const sent = JSON.parse(String(init?.body)) as Record<string, unknown>
        posts.push(sent)
        body = { reverted: ['x', 'y'], created_lost: [] }
      }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <DraftRevertProvider spaceId="s1" branchId="b1" files={FILES} frozen={frozen} onDone={onDone}>
        <RevertButton selection={{ all: true }} name="" text="Tout annuler" />
        <RevertButton selection={{ prefixes: ['sources/app/'] }} name="APP" />
        <DraftBlocks files={FILES} conflicts={new Set()} onOpen={vi.fn()} />
      </DraftRevertProvider>
    </QueryClientProvider>,
  )
  return { posts, onDone }
}

afterEach(() => vi.unstubAllGlobals())

describe('Annuler des modifications du brouillon (ticket 0016cb80)', () => {
  it('un bloc : confirmation qui liste les objets, puis le dossier est envoyé', async () => {
    const { posts, onDone } = setup()
    await userEvent.click(screen.getByRole('button', { name: 'Annuler la modification : Sources' }))
    const dialog = screen.getByRole('dialog', { name: 'Annuler des modifications' })
    expect(within(dialog).getByText('2 objets reviennent à la version publiée.')).toBeInTheDocument()
    expect(within(dialog).getByText('sources/app/manifest.yaml')).toBeInTheDocument()
    expect(within(dialog).queryByRole('alert')).not.toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Annuler 2 modifications' }))
    await waitFor(() => expect(posts).toEqual([{ prefixes: ['sources/'] }]))
    expect(onDone).toHaveBeenCalledWith(['2 modifications annulées.'])
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('un objet dans l’arbre ; un objet créé : la perte définitive est dite', async () => {
    const { posts } = setup()
    await userEvent.click(screen.getByRole('button', { name: /Déplier Référentiels/ }))
    await userEvent.click(screen.getByRole('button', { name: 'Annuler la modification : modele.schema.yaml' }))
    const dialog = screen.getByRole('dialog')
    expect(within(dialog).getByRole('alert')).toHaveTextContent('1 objet a été créé dans le brouillon : il sera perdu définitivement.')
    expect(within(dialog).queryByText(/recollectez/)).not.toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Annuler 1 modification' }))
    await waitFor(() => expect(posts).toEqual([{ paths: ['referentiels/neuf/modele.schema.yaml'] }]))
  })

  it('un dossier de l’arbre ; « Annuler » de la fenêtre referme sans rien envoyer', async () => {
    const { posts } = setup()
    await userEvent.click(screen.getByRole('button', { name: /Déplier Référentiels/ }))
    await userEvent.click(screen.getByRole('button', { name: 'Annuler la modification : langages/' }))
    expect(screen.getByText('1 objet revient à la version publiée.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Annuler' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(posts).toEqual([])
  })

  it('« Tout annuler » : le nombre d’objets, puis tout le brouillon', async () => {
    const { posts } = setup()
    await userEvent.click(screen.getByRole('button', { name: 'Tout annuler' }))
    expect(screen.getByText('4 objets reviennent à la version publiée.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Annuler 4 modifications' }))
    await waitFor(() => expect(posts).toEqual([{ all: true }]))
  })

  it('défaire la suppression d’une source : le bouton et la fenêtre disent qu’il faudra la recollecter', async () => {
    // Ticket 1e5b3664 : le raw de la source a quitté la base à sa suppression.
    const { posts } = setup()
    await userEvent.click(screen.getByRole('button', { name: 'Annuler la suppression : APP (il faudra la recollecter)' }))
    const dialog = screen.getByRole('dialog')
    expect(
      within(dialog).getByText(
        'La source app revient dans le brouillon sans ses objets raw, retirés de la base à sa suppression : recollectez-la pour les retrouver.',
      ),
    ).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Annuler 2 modifications' }))
    await waitFor(() => expect(posts).toEqual([{ prefixes: ['sources/app/'] }]))
  })

  it('publication en attente : aucun geste proposé', () => {
    setup(true)
    expect(screen.queryByRole('button', { name: 'Tout annuler' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Annuler la modification/ })).not.toBeInTheDocument()
  })
})
