import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import '../i18n'
import { ModelInspector } from '../referentiels/ModelInspector'
import type { RefModel } from '../referentiels/modelRules'
import { colorPosition, gaugeOf, scaleProblem } from './gauge'
import type { PropertySettings } from './valueKinds'

// Ticket 2cdb871a : choisir le contrôle « Jauge à traits », son échelle et sa coloration
// dans l'Inspecteur commun (ici, l'onglet Modèle d'un référentiel ; l'écran d'un type de
// carto utilise le même panneau).

const MODEL: RefModel = {
  title: 'Notes',
  type: 'object',
  'x-key': ['code'],
  required: ['code'],
  properties: { code: { type: 'string' }, criticite: { type: 'integer' } },
}

type Settings = Record<string, PropertySettings>

function Harness({
  name,
  model = MODEL,
  settings: initial = {},
  readOnly = false,
  onModel,
  onSettings,
  onInvalid = () => undefined,
}: {
  name: string
  model?: RefModel
  settings?: Settings
  readOnly?: boolean
  onModel?: (next: RefModel) => void
  onSettings?: (next: Settings) => void
  onInvalid?: (invalid: boolean) => void
}) {
  const [current, setCurrent] = useState(model)
  const [settings, setSettings] = useState<Settings>(initial)
  return (
    <ModelInspector
      model={current}
      saved={model}
      name={name}
      readOnly={readOnly}
      onApply={(next) => {
        setCurrent(next)
        onModel?.(next)
      }}
      onInvalid={onInvalid}
      settings={settings}
      savedSettings={initial}
      onSettings={(next) => {
        setSettings(next)
        onSettings?.(next)
      }}
    />
  )
}

const props = (model: RefModel) => model.properties as Record<string, Record<string, unknown>>

describe('Jauge à traits : réglage dans l’Inspecteur (ticket 2cdb871a)', () => {
  it('règles de l’échelle et couleur selon la coloration', () => {
    expect(scaleProblem(1, 5)).toBeNull()
    expect(scaleProblem(1, undefined)).toBe('bounds')
    expect(scaleProblem(5, 5)).toBe('order')
    expect(scaleProblem(0, 12)).toBe('steps')
    const schema = { type: 'integer', minimum: 1, maximum: 5 }
    const risk = gaugeOf(schema, { controle: { type: 'jauge', coloration: 'risque' } })!
    expect(colorPosition(1, risk)).toBe(0)
    expect(colorPosition(5, risk)).toBe(1)
    const better = gaugeOf(schema, { controle: { type: 'jauge', coloration: 'amelioration' } })!
    expect(colorPosition(5, better)).toBe(0)
    expect(gaugeOf({ type: 'string' }, { controle: { type: 'jauge' } })).toBeNull()
    expect(gaugeOf(schema, {})).toBeNull()
  })

  it('critères 1 et 2 : Jauge choisie, échelle 1–5 proposée, coloration Risque ; aperçu', async () => {
    const onModel = vi.fn()
    const onSettings = vi.fn()
    render(<Harness name="criticite" onModel={onModel} onSettings={onSettings} />)
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Modifier Contrôle de la fiche' }))
    await user.click(screen.getByRole('radio', { name: 'Jauge à traits' }))
    expect(props(onModel.mock.calls.at(-1)![0]).criticite).toEqual({ type: 'integer', minimum: 1, maximum: 5 })
    expect(onSettings.mock.calls.at(-1)![0]).toEqual({ criticite: { controle: { type: 'jauge', coloration: 'risque' } } })
    expect(screen.getByText('Coloration')).toBeInTheDocument()
    expect(screen.getByText('Risque (plus grand = rouge)')).toBeInTheDocument()
    const preview = screen.getByRole('group', { name: 'Aperçu' })
    expect(within(preview).getByRole('slider')).toHaveAttribute('aria-valuemax', '5')

    await user.click(screen.getByRole('button', { name: 'Modifier Coloration' }))
    await user.click(screen.getByRole('radio', { name: 'Amélioration (plus grand = vert)' }))
    expect(onSettings.mock.calls.at(-1)![0]).toEqual({ criticite: { controle: { type: 'jauge', coloration: 'amelioration' } } })
  })

  it('critère 5 : repasser en Automatique retire l’entrée, l’échelle reste dans le schéma', async () => {
    const onModel = vi.fn()
    const onSettings = vi.fn()
    const model = { ...MODEL, properties: { ...props(MODEL), criticite: { type: 'integer', minimum: 1, maximum: 5 } } }
    render(
      <Harness
        name="criticite"
        model={model}
        settings={{ criticite: { controle: { type: 'jauge', coloration: 'risque' }, aide: 'gardée' } }}
        onModel={onModel}
        onSettings={onSettings}
      />,
    )
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Modifier Contrôle de la fiche' }))
    await user.click(screen.getByRole('radio', { name: 'Échelle (auto)' }))
    expect(onSettings.mock.calls.at(-1)![0]).toEqual({ criticite: { aide: 'gardée' } })
    expect(props(onModel.mock.calls.at(-1)![0]).criticite).toEqual({ type: 'integer', minimum: 1, maximum: 5 })
    expect(screen.queryByText('Coloration')).not.toBeInTheDocument()
  })

  it('critère 4 : une échelle de 13 traits est refusée, l’enregistrement attend', async () => {
    const onInvalid = vi.fn()
    const onModel = vi.fn()
    const model = { ...MODEL, properties: { ...props(MODEL), criticite: { type: 'integer', minimum: 0, maximum: 5 } } }
    render(
      <Harness
        name="criticite"
        model={model}
        settings={{ criticite: { controle: { type: 'jauge' } } }}
        onInvalid={onInvalid}
        onModel={onModel}
      />,
    )
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Modifier Maximum' }))
    const field = screen.getByRole('spinbutton', { name: 'Maximum' })
    await user.clear(field)
    await user.type(field, '12{Enter}')
    expect(screen.getByText('10 traits au plus.')).toBeInTheDocument()
    expect(onInvalid).toHaveBeenLastCalledWith(true)
    // La saisie refusée reste dans le panneau : le modèle n'a pas reçu 12.
    expect(onModel.mock.calls.some(([next]) => props(next).criticite.maximum === 12)).toBe(false)
  })

  it('critère 3 : une propriété texte n’a pas l’option Jauge', async () => {
    render(<Harness name="code" />)
    await userEvent.setup().click(screen.getByRole('button', { name: 'Modifier Contrôle de la fiche' }))
    expect(screen.queryByRole('radio', { name: 'Jauge à traits' })).not.toBeInTheDocument()
    expect(screen.getByRole('radio', { name: 'Texte (auto)' })).toBeInTheDocument()
  })

  it('critère 6 : sans droit d’écriture, le réglage est en lecture seule', () => {
    render(<Harness name="criticite" settings={{ criticite: { controle: { type: 'jauge' } } }} readOnly />)
    expect(screen.queryByRole('button', { name: 'Modifier Contrôle de la fiche' })).not.toBeInTheDocument()
    expect(screen.getByText('Jauge à traits')).toBeInTheDocument()
  })
})
