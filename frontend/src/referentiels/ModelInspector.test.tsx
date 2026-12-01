import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import '../i18n'
import { ModelInspector } from './ModelInspector'
import type { RefModel } from './modelRules'
import { INSPECTOR_SETTINGS, settingsFor } from '../propertyGrid/PropertyInspector'

// Ticket 2795a926 : l'Inspecteur commun dans l'onglet Modèle d'un référentiel.

const ICONS: RefModel = {
  title: 'Icônes',
  type: 'object',
  'x-key': ['code'],
  required: ['code'],
  properties: { code: { type: 'string' }, svg: { type: 'string' } },
}

function show(props: { name?: string | null; readOnly?: boolean; onApply?: (next: RefModel) => void } = {}) {
  return render(
    <ModelInspector
      model={ICONS}
      saved={ICONS}
      name={props.name === undefined ? 'svg' : props.name}
      readOnly={props.readOnly ?? false}
      onApply={props.onApply ?? (() => undefined)}
      onInvalid={() => undefined}
    />,
  )
}

describe('Inspecteur commun dans l’onglet Modèle d’un référentiel (ticket 2795a926)', () => {
  it('chaque réglage déclare les genres de schéma auxquels il s’applique', () => {
    expect(settingsFor('carto_type')).toContain('category')
    expect(settingsFor('referentiel')).not.toContain('category')
    expect(settingsFor('referentiel')).toEqual(expect.arrayContaining(['title', 'default']))
    expect(INSPECTOR_SETTINGS.every((s) => s.kinds.length > 0)).toBe(true)
  })

  it('« svg » choisi : l’Inspecteur s’ouvre, sans « Catégorie » ni « Masquer dans les fiches » (critère 2)', () => {
    show()
    expect(screen.getByRole('region', { name: 'Réglages de svg' })).toBeInTheDocument()
    expect(screen.getByText('Libellé')).toBeInTheDocument()
    expect(screen.queryByText('Catégorie')).not.toBeInTheDocument()
    expect(screen.queryByText('Masquer dans les fiches')).not.toBeInTheDocument()
  })

  it('un réglage s’applique au modèle en mémoire, enregistré ensuite avec le modèle', async () => {
    const onApply = vi.fn()
    show({ onApply })
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Modifier Libellé' }))
    await user.type(screen.getByRole('textbox', { name: 'Libellé' }), 'Tracé SVG{Enter}')
    const next = onApply.mock.calls.at(-1)![0] as RefModel
    expect((next.properties as Record<string, Record<string, unknown>>).svg.title).toBe('Tracé SVG')
    expect(next['x-key']).toEqual(['code'])
  })

  it('sans le droit d’écriture : Inspecteur en lecture seule (critère 3)', () => {
    show({ readOnly: true })
    expect(screen.queryByRole('button', { name: 'Modifier Libellé' })).not.toBeInTheDocument()
  })

  it('aucun champ choisi : l’invitation à en choisir un', () => {
    show({ name: null })
    expect(screen.getByText('Choisissez une propriété dans la liste pour voir ses réglages.')).toBeInTheDocument()
  })
})
