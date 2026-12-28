import { Component } from 'react'
import type { ReactNode } from 'react'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '../apiClient'
import { EnrichPanel } from './EnrichPanel'

const scope = (name: string, readonly: Record<string, unknown>, description = '') => ({
  name,
  business_name: '',
  description,
  concept: '',
  tags: [],
  readonly,
})

afterEach(() => vi.restoreAllMocks())

describe('Enrichissement — description de la source (bug f578d601)', () => {
  it('montre la valeur lue dans la source, marquée « de la source », sans la recopier dans le champ', async () => {
    vi.spyOn(api, 'getEnrichment').mockResolvedValue({
      path: 'DIM_CUSTOMER',
      title: 'DIM_CUSTOMER',
      object: scope('', { description: 'Comptes clients (commentaire Snowflake)', type: 'table' }),
      fields: [scope('ID', { type: 'NUMBER' }, 'Rédigée')],
    })
    render(
      <QueryClientProvider client={new QueryClient()}>
        <EnrichPanel spaceId="s" branchId="b" slug="snow" path="DIM_CUSTOMER" onClose={() => undefined} onSaved={() => undefined} />
      </QueryClientProvider>,
    )
    expect(await screen.findByText(/Description de la source : Comptes clients \(commentaire Snowflake\)/)).toBeInTheDocument()
    expect(screen.getByText('de la source')).toBeInTheDocument()
    const [objectDescription] = screen.getAllByLabelText('Description métier')
    expect(objectDescription).toHaveValue('')
    // La clé reste listée en lecture seule seulement quand elle n'a pas de valeur montrée.
    expect(screen.getAllByText(/Lecture seule: type$/)).toHaveLength(2)
  })
})

// Bug C11 (cause commune n° 4, ticket 83b95514) : le panneau ne garde que ce que la personne
// a modifié ; une relecture qui ajoute ou retire un champ ne fait plus planter l'écran, et
// « Enregistrer » n'envoie que les clés modifiées.
class Catch extends Component<{ children: ReactNode }, { error: string | null }> {
  state = { error: null as string | null }
  static getDerivedStateFromError(error: Error) {
    return { error: String(error) }
  }
  render() {
    return this.state.error ? <p data-testid="crash">{this.state.error}</p> : this.props.children
  }
}

describe('Enrichissement — relecture pendant la saisie (bug C11)', () => {
  const plain = (name: string, description = '') => scope(name, {}, description)
  let fields: { name: string; description: string }[] = []
  let puts: unknown[] = []

  function mount() {
    vi.spyOn(api, 'getEnrichment').mockImplementation(async () => ({
      path: 'orders.yaml',
      title: 'Order',
      object: plain(''),
      fields: fields.map((f) => plain(f.name, f.description)),
    }))
    vi.spyOn(api, 'enrichAsset').mockImplementation(async (_s, _b, _slug, body) => {
      puts.push(body)
      return { ok: true, commit: null }
    })
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <Catch>
          <EnrichPanel spaceId="s" branchId="b" slug="shop" path="orders.yaml" onClose={() => undefined} onSaved={() => undefined} />
        </Catch>
      </QueryClientProvider>,
    )
    return client
  }

  beforeEach(() => {
    fields = [{ name: 'id', description: '' }]
    puts = []
  })

  it('un champ exposé ailleurs apparaît, sans exception, et la saisie reste', async () => {
    const client = mount()
    const inputs = await screen.findAllByLabelText('Nom métier')
    fireEvent.change(inputs[0], { target: { value: 'Commande' } })
    fields = [...fields, { name: 'total', description: '' }]
    await act(async () => {
      await client.invalidateQueries({ queryKey: ['enrichment'] })
    })
    expect(screen.queryByTestId('crash')).toBeNull()
    await waitFor(() => expect(screen.getAllByLabelText('Nom métier')).toHaveLength(3))
    expect(screen.getByText('total')).toBeInTheDocument()
    expect(screen.getAllByLabelText('Nom métier')[0]).toHaveValue('Commande')
  })

  it('un champ disparu pendant la saisie : ni exception, ni envoi pour lui', async () => {
    fields = [{ name: 'id', description: '' }, { name: 'total', description: '' }]
    const client = mount()
    const inputs = await screen.findAllByLabelText('Nom métier')
    fireEvent.change(inputs[2], { target: { value: 'Montant' } })
    fireEvent.change(inputs[0], { target: { value: 'Commande' } })
    fields = [{ name: 'id', description: '' }]
    await act(async () => {
      await client.invalidateQueries({ queryKey: ['enrichment'] })
    })
    expect(screen.queryByTestId('crash')).toBeNull()
    await waitFor(() => expect(screen.getAllByLabelText('Nom métier')).toHaveLength(2))
    fireEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(puts).toHaveLength(1))
    expect(puts[0]).toEqual({ path: 'orders.yaml', obj: { business_name: 'Commande' }, fields: {} })
  })

  it('« Enregistrer » n’envoie que les clés modifiées : une description écrite ailleurs n’est pas écrasée', async () => {
    const client = mount()
    const inputs = await screen.findAllByLabelText('Nom métier')
    fireEvent.change(inputs[0], { target: { value: 'Commande' } })
    fields = [{ name: 'id', description: 'Écrite ailleurs' }]
    await act(async () => {
      await client.invalidateQueries({ queryKey: ['enrichment'] })
    })
    await waitFor(() => expect(screen.getAllByLabelText('Description métier')[1]).toHaveValue('Écrite ailleurs'))
    fireEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(puts).toHaveLength(1))
    expect(puts[0]).toEqual({ path: 'orders.yaml', obj: { business_name: 'Commande' }, fields: {} })
  })

  it('étiquettes nettoyées, champ vidé envoyé vide, aucune modification : rien d’écrasé', async () => {
    fields = [{ name: 'id', description: 'Ancienne' }]
    mount()
    await screen.findAllByLabelText('Nom métier')
    fireEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(puts).toHaveLength(1))
    expect(puts[0]).toEqual({ path: 'orders.yaml', obj: null, fields: {} })
    fireEvent.change(screen.getAllByLabelText('Étiquettes (séparées par des virgules)')[1], { target: { value: ' a, ,b ' } })
    fireEvent.change(screen.getAllByLabelText('Description métier')[1], { target: { value: '' } })
    fireEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(puts).toHaveLength(2))
    expect(puts[1]).toEqual({ path: 'orders.yaml', obj: null, fields: { id: { tags: ['a', 'b'], description: '' } } })
  })

  it('erreur du serveur : le message s’affiche, la saisie reste', async () => {
    mount()
    vi.spyOn(api, 'enrichAsset').mockRejectedValue(new Error('refusé'))
    const inputs = await screen.findAllByLabelText('Nom métier')
    fireEvent.change(inputs[0], { target: { value: 'Commande' } })
    fireEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(document.querySelector('.error-list, [role="alert"]')).not.toBeNull())
    expect(screen.getAllByLabelText('Nom métier')[0]).toHaveValue('Commande')
  })
})

// Ticket 2 de l'epic « Ne jamais perdre une saisie » (scénario 3) : fermer le panneau avec
// une saisie en cours ouvre la fenêtre de la garde.
describe('Enrichissement — garde de sortie à la fermeture du panneau', () => {
  let puts: unknown[] = []
  let onClose = vi.fn()

  function mount() {
    puts = []
    onClose = vi.fn()
    vi.spyOn(api, 'getEnrichment').mockResolvedValue({
      path: 'orders.yaml',
      title: 'Order',
      object: scope('', {}),
      fields: [scope('id', {})],
    })
    vi.spyOn(api, 'enrichAsset').mockImplementation(async (_s, _b, _slug, body) => {
      puts.push(body)
      return { ok: true, commit: null }
    })
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <EnrichPanel spaceId="s" branchId="b" slug="shop" path="orders.yaml" onClose={onClose} onSaved={() => undefined} />
      </QueryClientProvider>,
    )
  }
  const guard = () => screen.queryByRole('dialog', { name: 'Modifications non enregistrées' })

  it('aucune modification, ou modification annulée à la main : « Annuler » ferme sans fenêtre', async () => {
    mount()
    const [name] = await screen.findAllByLabelText('Nom métier')
    fireEvent.click(screen.getByRole('button', { name: 'Annuler' }))
    expect(guard()).toBeNull()
    expect(onClose).toHaveBeenCalledTimes(1)
    fireEvent.change(name, { target: { value: 'Commande' } })
    fireEvent.change(name, { target: { value: '' } })
    fireEvent.click(screen.getByRole('button', { name: 'Annuler' }))
    expect(guard()).toBeNull()
    expect(onClose).toHaveBeenCalledTimes(2)
  })

  it('saisie en cours : « Annuler » ouvre la garde ; « Rester » garde la saisie', async () => {
    mount()
    const [name] = await screen.findAllByLabelText('Nom métier')
    fireEvent.change(name, { target: { value: 'Commande' } })
    fireEvent.click(screen.getByRole('button', { name: 'Annuler' }))
    expect(guard()).not.toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Rester' }))
    expect(guard()).toBeNull()
    expect(onClose).not.toHaveBeenCalled()
    expect(screen.getAllByLabelText('Nom métier')[0]).toHaveValue('Commande')
  })

  it('« Quitter sans enregistrer » : le panneau se ferme sans rien envoyer', async () => {
    mount()
    const [name] = await screen.findAllByLabelText('Nom métier')
    fireEvent.change(name, { target: { value: 'Commande' } })
    fireEvent.click(screen.getByRole('button', { name: 'Annuler' }))
    fireEvent.click(screen.getByRole('button', { name: 'Quitter sans enregistrer' }))
    expect(onClose).toHaveBeenCalledTimes(1)
    expect(puts).toHaveLength(0)
  })

  it('« Enregistrer et quitter » réussi : la saisie part, puis le panneau se ferme', async () => {
    mount()
    const [name] = await screen.findAllByLabelText('Nom métier')
    fireEvent.change(name, { target: { value: 'Commande' } })
    fireEvent.click(screen.getByRole('button', { name: 'Annuler' }))
    fireEvent.click(screen.getByRole('button', { name: 'Enregistrer et quitter' }))
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1))
    expect(puts).toEqual([{ path: 'orders.yaml', obj: { business_name: 'Commande' }, fields: {} }])
  })

  it('« Enregistrer et quitter » refusé : le panneau reste, saisie intacte, erreur visible', async () => {
    mount()
    vi.spyOn(api, 'enrichAsset').mockRejectedValue(new Error('refusé'))
    const [name] = await screen.findAllByLabelText('Nom métier')
    fireEvent.change(name, { target: { value: 'Commande' } })
    fireEvent.click(screen.getByRole('button', { name: 'Annuler' }))
    fireEvent.click(screen.getByRole('button', { name: 'Enregistrer et quitter' }))
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    expect(guard()).toBeNull()
    expect(onClose).not.toHaveBeenCalled()
    expect(screen.getAllByLabelText('Nom métier')[0]).toHaveValue('Commande')
  })

  it('après un enregistrement réussi : « Annuler » ferme sans fenêtre', async () => {
    mount()
    const [name] = await screen.findAllByLabelText('Nom métier')
    fireEvent.change(name, { target: { value: 'Commande' } })
    fireEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(puts).toHaveLength(1))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeEnabled())
    fireEvent.click(screen.getByRole('button', { name: 'Annuler' }))
    expect(guard()).toBeNull()
    expect(onClose).toHaveBeenCalledTimes(1)
  })
})
