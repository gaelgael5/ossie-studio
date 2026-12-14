import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import '../i18n'
import type { RawContractObject } from '../apiClient'
import { ContractPropertyFilter, MAX_MATCHES, findProperties } from './ContractPropertyFilter'

// Filtre des propriétés d'un contrat OpenAPI (Gael, 04/12/2026).

function obj(name: string, props: [string, string][], extra: Partial<RawContractObject> = {}): RawContractObject {
  return {
    name, file: '', description: '', shape: {} as RawContractObject['shape'], extends: [],
    properties: props.map(([n, d]) => ({ name: n, required: false, description: d, schema: {} as RawContractObject['shape'] })),
    ...extra,
  }
}

const SCHEMAS = {
  Order: obj('Order', [['orderNumber', 'Numéro de la commande'], ['clientAccount', '']]),
  ReviewPosted: obj('ReviewPosted', [['reviewRef', 'Référence de l’avis sur la commande'], ['éditionType', 'Type']]),
  body: obj('body', [['orderId', '']], { inline: 'body' }),
}

describe('findProperties', () => {
  it('nom ou description, sans casse ni accents ; objets et objets décrits sur place', () => {
    expect(findProperties(SCHEMAS, 'ORDER').map((m) => `${m.object}/${m.property}`)).toEqual([
      'Order/', 'Order/orderNumber', 'body/orderId',
    ])
    expect(findProperties(SCHEMAS, 'commande').map((m) => m.property)).toEqual(['orderNumber', 'reviewRef'])
    expect(findProperties(SCHEMAS, 'editiontype').map((m) => m.property)).toEqual(['éditionType'])
  })

  it('saisie vide ou blanche : rien', () => {
    expect(findProperties(SCHEMAS, '')).toEqual([])
    expect(findProperties(SCHEMAS, '   ')).toEqual([])
  })
})

describe('ContractPropertyFilter', () => {
  it('résultats cliquables : ouvre l’objet', async () => {
    const onPick = vi.fn()
    const onQuery = vi.fn()
    render(<ContractPropertyFilter schemas={SCHEMAS} query="order" onQuery={onQuery} onPick={onPick} titleOf={(n) => (n === 'body' ? 'Le paquet envoyé' : n)} />)
    expect(screen.getByText('3 résultats — cliquez pour ouvrir l’objet.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Le paquet envoyé › orderId' }))
    expect(onPick).toHaveBeenCalledWith('body')
    await userEvent.type(screen.getByLabelText('Filtrer les propriétés'), 'x')
    expect(onQuery).toHaveBeenCalledWith('orderx')
  })

  it('aucun résultat ; au-delà du plafond, invitation à préciser', () => {
    const { rerender } = render(<ContractPropertyFilter schemas={SCHEMAS} query="zzz" onQuery={vi.fn()} onPick={vi.fn()} titleOf={(n) => n} />)
    expect(screen.getByText('Aucune propriété ni aucun objet ne correspond.')).toBeInTheDocument()
    const many = { Big: obj('Big', Array.from({ length: MAX_MATCHES + 5 }, (_, i) => [`champ${i}`, ''] as [string, string])) }
    rerender(<ContractPropertyFilter schemas={many} query="champ" onQuery={vi.fn()} onPick={vi.fn()} titleOf={(n) => n} />)
    expect(screen.getByText(`${MAX_MATCHES} premiers résultats sur ${MAX_MATCHES + 5} : précisez la saisie.`)).toBeInTheDocument()
    expect(screen.getAllByRole('listitem')).toHaveLength(MAX_MATCHES)
  })
})
