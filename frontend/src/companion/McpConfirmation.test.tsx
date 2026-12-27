import { render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { describe, expect, it } from 'vitest'
import '../i18n'
import { type LiveReply, type WriteRequest, applyEvent } from './CompanionProvider'
import { WriteConfirmation } from './WriteConfirmation'

// Ticket e1c4c9ae : la demande de confirmation d'un appel à un MCP supplémentaire dit
// chez qui l'appel part, et ne promet pas le brouillon d'Ossie-studio.

const EMPTY: LiveReply = { prompt: '', attachments: [], parts: [], pending: '', tools: [], confirmations: [], error: null }

function show(request: WriteRequest) {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <WriteConfirmation request={request} />
    </QueryClientProvider>,
  )
}

describe('Confirmation d’un appel à un MCP supplémentaire', () => {
  it('la demande reçue garde le libellé du MCP', () => {
    const reply = applyEvent(EMPTY, {
      type: 'confirm',
      tool: 'create_page',
      tool_call_id: 'c1',
      arguments: { title: 'Note' },
      destructive: false,
      server: 'Notion',
    })
    expect(reply.confirmations).toEqual([
      { id: 'c1', tool: 'create_page', arguments: { title: 'Note' }, destructive: false, server: 'Notion' },
    ])
  })

  it('une primitive d’Ossie-studio ne porte pas de MCP', () => {
    const reply = applyEvent(EMPTY, { type: 'confirm', tool: 'update_asset', tool_call_id: 'c2', arguments: {}, destructive: false })
    expect(reply.confirmations[0]).not.toHaveProperty('server')
  })

  it('la carte nomme le MCP, l’outil et ses arguments, et dit que l’appel sort d’Ossie-studio', () => {
    show({ id: 'c1', tool: 'create_page', arguments: { title: 'Note' }, destructive: false, server: 'Notion' })
    const card = screen.getByRole('group', { name: 'Le compagnon demande à appeler un service externe' })
    expect(card).toHaveTextContent('Outil du MCP « Notion » :')
    expect(card).toHaveTextContent('create_page')
    expect(card).toHaveTextContent('Note')
    expect(card).toHaveTextContent('il ne passe pas par votre brouillon')
    expect(card).not.toHaveTextContent('La modification ira dans votre brouillon')
    expect(screen.getByRole('button', { name: 'Accepter' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Refuser' })).toBeInTheDocument()
  })

  it('une écriture dans Ossie-studio garde sa carte habituelle', () => {
    show({ id: 'c2', tool: 'update_asset', arguments: {}, destructive: false })
    const card = screen.getByRole('group', { name: 'Le compagnon demande à modifier' })
    expect(card).toHaveTextContent('La modification ira dans votre brouillon')
    expect(card).not.toHaveTextContent('service externe')
  })
})

describe('Confirmation d’une écriture dans un autre espace (ticket b8198b6f)', () => {
  const other_space = { slug: 'sud', name: 'Librairie sud' }

  it('la demande reçue garde l’espace visé, et n’en porte pas quand c’est celui de la conversation', () => {
    const confirm = { type: 'confirm' as const, tool: 'update_asset', tool_call_id: 'c1', arguments: {} }
    expect(applyEvent(EMPTY, { ...confirm, other_space }).confirmations[0]!.otherSpace).toEqual(other_space)
    expect(applyEvent(EMPTY, confirm).confirmations[0]).not.toHaveProperty('otherSpace')
  })

  it('la carte le signale et le nomme ; dans le même espace, elle ne dit rien de plus', () => {
    show({ id: 'c1', tool: 'update_asset', arguments: {}, destructive: false, otherSpace: other_space })
    show({ id: 'c2', tool: 'update_asset', arguments: {}, destructive: false })
    const [other, same] = screen.getAllByRole('group', { name: 'Le compagnon demande à modifier' })
    expect(other).toHaveTextContent('Autre espace')
    expect(other).toHaveTextContent('Cette modification concerne l’espace « Librairie sud » (sud)')
    expect(same).not.toHaveTextContent('espace')
  })
})
