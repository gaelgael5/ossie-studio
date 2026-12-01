import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import '../i18n'
import { ModelInspector } from '../referentiels/ModelInspector'
import type { RefModel } from '../referentiels/modelRules'
import { PropertySheet } from './PropertySheet'
import { sheetUiSchema } from './uischema'
import { GridValue } from './valueKinds'
import type { PropertySettings } from './valueKinds'

// Ticket 586cb202 : une propriété booléenne affichée en badge, avec un libellé par valeur
// et « Ne rien afficher ».

const FLAG = { type: 'boolean' }
const EXPOSED: PropertySettings = {
  affichage: { rendu: 'badge', valeurs: { true: { libelle: 'Exposé', couleur: '#2e7d32' }, false: { masquer: true } } },
}

describe('Booléen affiché en badge (ticket 586cb202)', () => {
  it('critère 1 : vrai = badge vert « Exposé » ; faux = rien ; sans réglage : affichage d’avant', () => {
    const shown = render(<GridValue schema={FLAG} value={true} settings={EXPOSED} />)
    const badge = shown.container.querySelector('.pv-badge') as HTMLElement
    expect(badge).toHaveTextContent('Exposé')
    expect(badge.style.background).toBe('rgb(46, 125, 50)')
    shown.unmount()
    const hidden = render(<GridValue schema={FLAG} value={false} settings={EXPOSED} />)
    expect(hidden.container.textContent).toBe('')
    hidden.unmount()
    render(<GridValue schema={FLAG} value={true} settings={{}} />)
    expect(document.body.textContent).toBe('Oui')
  })

  it('fiche : valeur absente « — » ; l’édition garde la case à cocher', async () => {
    const onChange = vi.fn()
    function Sheet() {
      const [data, setData] = useState<Record<string, unknown>>({})
      return (
        <PropertySheet
          schema={{ type: 'object', properties: { expose: FLAG } }}
          uischema={sheetUiSchema([{ label: null, names: ['expose'] }])}
          data={data}
          saved={{}}
          readOnly={false}
          label="Fiche"
          settings={{ expose: EXPOSED }}
          onChange={(next) => {
            setData(next)
            onChange(next)
          }}
        />
      )
    }
    render(<Sheet />)
    expect(screen.getByRole('button', { name: 'Modifier expose' })).toHaveTextContent('—')
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Modifier expose' }))
    await user.click(screen.getByRole('checkbox', { name: 'expose' }))
    expect(onChange).toHaveBeenLastCalledWith({ expose: true })
    expect(screen.getByText('Exposé')).toBeInTheDocument()
  })

  it('fenêtre : deux lignes Vrai / Faux, libellé, couleur et « Ne rien afficher »', async () => {
    const model: RefModel = { title: 'Apps', type: 'object', 'x-key': ['code'], required: ['code'], properties: { code: { type: 'string' }, expose: FLAG } }
    const onSettings = vi.fn()
    function Harness() {
      const [settings, setSettings] = useState<Record<string, PropertySettings>>({})
      return (
        <ModelInspector
          model={model}
          saved={model}
          name="expose"
          readOnly={false}
          onApply={() => undefined}
          onInvalid={() => undefined}
          settings={settings}
          savedSettings={{}}
          onSettings={(next) => {
            setSettings(next)
            onSettings(next)
          }}
          display={{ icons: [], canCreateIcons: false }}
        />
      )
    }
    render(<Harness />)
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Personnaliser l’affichage' }))
    const dialog = screen.getByRole('dialog', { name: 'Affichage de « expose »' })
    expect(within(dialog).getByRole('radio', { name: 'Badge' })).toHaveAttribute('aria-checked', 'true')
    await user.type(within(dialog).getByRole('textbox', { name: 'Libellé de Vrai' }), 'Exposé')
    await user.click(within(dialog).getByRole('checkbox', { name: 'Ne rien afficher pour Faux' }))
    expect(within(dialog).getByText('(rien)')).toBeInTheDocument()
    expect(within(dialog).getByText('Exposé').closest('.pv-badge')).not.toBeNull()
    await user.click(within(dialog).getByRole('button', { name: 'Appliquer' }))
    expect(onSettings).toHaveBeenLastCalledWith({
      expose: { affichage: { rendu: 'badge', valeurs: { true: { couleur: '#2563eb', libelle: 'Exposé' }, false: { masquer: true } } } },
    })
  })
})
