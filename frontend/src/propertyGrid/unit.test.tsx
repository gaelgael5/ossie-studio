import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import { withUnit } from '../format'
import { ModelInspector } from '../referentiels/ModelInspector'
import type { RefModel } from '../referentiels/modelRules'
import { PropertySheet } from './PropertySheet'
import { sheetUiSchema } from './uischema'
import { CompactValue, GridValue } from './valueKinds'
import type { PropertySettings } from './valueKinds'

// Ticket 8c442f92 : unité d'une propriété numérique, avant ou après la valeur.

const NBSP = String.fromCharCode(0xa0)
const DAYS: PropertySettings = { unite: { texte: 'j', position: 'apres' } }
const DOLLARS: PropertySettings = { unite: { texte: '$', position: 'avant' } }

afterEach(async () => {
  localStorage.clear()
  await i18n.changeLanguage('fr')
})

describe('Unité d’une propriété numérique (ticket 8c442f92)', () => {
  it('espace insécable ; `%` selon l’usage de la culture', () => {
    expect(withUnit('12', { texte: 'j' }, 'fr-FR')).toBe(`12${NBSP}j`)
    expect(withUnit('12', { texte: '$', position: 'avant' }, 'en-US')).toBe(`$${NBSP}12`)
    expect(withUnit('12', { texte: '%' }, 'en-US')).toBe('12%')
    expect(withUnit('12', { texte: '%' }, 'fr-FR')).toMatch(new RegExp('^12[' + String.fromCharCode(0xa0, 0x202f) + ']%$'))
    expect(withUnit('12', undefined, 'fr-FR')).toBe('12')
  })

  it('critères 1, 2 et 4 : « 12 j » en fiche et en liste ; « $ 3,500 » en en-US ; sans unité, inchangé', async () => {
    await i18n.changeLanguage('fr-FR')
    const fr = render(
      <>
        <GridValue schema={{ type: 'integer' }} value={12} settings={DAYS} />
        <span>|</span>
        <CompactValue schema={{ type: 'integer' }} value={12} settings={DAYS} />
        <span>|</span>
        <GridValue schema={{ type: 'integer' }} value={12} />
      </>,
    )
    expect(fr.container.textContent).toBe(`12${NBSP}j|12${NBSP}j|12`)
    fr.unmount()
    await i18n.changeLanguage('en-US')
    render(<GridValue schema={{ type: 'number' }} value={3500} settings={DOLLARS} />)
    expect(document.body.textContent).toBe(`$${NBSP}3,500`)
  })

  it('édition : l’unité affichée à côté du champ, non saisie', async () => {
    await i18n.changeLanguage('fr-FR')
    const onChange = vi.fn()
    function Sheet() {
      const [data, setData] = useState<Record<string, unknown>>({ charge: 12 })
      return (
        <PropertySheet
          schema={{ type: 'object', properties: { charge: { type: 'integer' } } }}
          uischema={sheetUiSchema([{ label: null, names: ['charge'] }])}
          data={data}
          saved={{ charge: 12 }}
          readOnly={false}
          label="Fiche"
          settings={{ charge: DAYS }}
          onChange={(next) => {
            setData(next)
            onChange(next)
          }}
        />
      )
    }
    render(<Sheet />)
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Modifier charge' }))
    const input = screen.getByRole('textbox', { name: 'charge' })
    expect(input.parentElement).toHaveTextContent('j')
    await user.clear(input)
    await user.type(input, '15')
    expect(onChange).toHaveBeenLastCalledWith({ charge: 15 })
  })

  it('Inspecteur : unité et position écrites ; 13 caractères refusés (critère 3)', async () => {
    const model: RefModel = {
      title: 'Apps',
      type: 'object',
      'x-key': ['code'],
      required: ['code'],
      properties: { code: { type: 'string' }, charge: { type: 'integer' } },
    }
    const onSettings = vi.fn()
    const onInvalid = vi.fn()
    function Harness() {
      const [settings, setSettings] = useState<Record<string, PropertySettings>>({})
      return (
        <ModelInspector
          model={model}
          saved={model}
          name="charge"
          readOnly={false}
          onApply={() => undefined}
          onInvalid={onInvalid}
          settings={settings}
          savedSettings={{}}
          onSettings={(next) => {
            setSettings(next)
            onSettings(next)
          }}
        />
      )
    }
    render(<Harness />)
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Modifier Unité' }))
    await user.type(screen.getByRole('textbox', { name: 'Unité' }), 'j{Enter}')
    expect(onSettings).toHaveBeenLastCalledWith({ charge: { unite: { texte: 'j', position: 'apres' } } })
    await user.click(screen.getByRole('button', { name: 'Modifier Position de l’unité' }))
    await user.click(screen.getByRole('radio', { name: 'Avant la valeur' }))
    expect(onSettings).toHaveBeenLastCalledWith({ charge: { unite: { texte: 'j', position: 'avant' } } })
    await user.click(screen.getByRole('button', { name: 'Modifier Unité' }))
    await user.clear(screen.getByRole('textbox', { name: 'Unité' }))
    await user.type(screen.getByRole('textbox', { name: 'Unité' }), 'abcdefghijklm{Enter}')
    expect(screen.getByText('12 caractères au plus.')).toBeInTheDocument()
    expect(onInvalid).toHaveBeenLastCalledWith(true)
  })
})
