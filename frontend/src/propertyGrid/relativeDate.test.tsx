import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import { relativeDate } from '../format'
import { ModelInspector } from '../referentiels/ModelInspector'
import type { RefModel } from '../referentiels/modelRules'
import { CompactValue, GridValue } from './valueKinds'
import type { PropertySettings } from './valueKinds'

// Ticket e16e6698 : afficher une date en relatif (« il y a 3 mois », « dans 12 jours »).

const TODAY = new Date(2026, 11, 1, 10, 0, 0)
const DATE = { type: 'string', format: 'date' }
const RELATIVE: PropertySettings = { controle: { type: 'date_relative' } }

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(TODAY)
})

afterEach(async () => {
  vi.useRealTimers()
  localStorage.clear()
  await i18n.changeLanguage('fr')
})

describe('Date relative (ticket e16e6698)', () => {
  it('plusieurs écarts, deux cultures', () => {
    expect(relativeDate('2026-08-14', 'fr-FR', TODAY)).toEqual({ text: 'il y a 4 mois', exact: '14/08/2026' })
    expect(relativeDate('2026-12-13', 'fr-FR', TODAY)?.text).toBe('dans 12 jours')
    expect(relativeDate('2026-12-01', 'fr-FR', TODAY)?.text).toBe('aujourd’hui')
    expect(relativeDate('2026-11-30', 'fr-FR', TODAY)?.text).toBe('hier')
    expect(relativeDate('2026-11-26', 'fr-FR', TODAY)?.text).toBe('il y a 5 jours')
    expect(relativeDate('2028-12-01', 'fr-FR', TODAY)?.text).toBe('dans 2 ans')
    expect(relativeDate('2026-08-14', 'en-US', TODAY)).toEqual({ text: '4 months ago', exact: '8/14/2026' })
    expect(relativeDate('pas une date', 'fr-FR', TODAY)).toBeNull()
  })

  it('critères 1 et 4 : en grille et en liste, la date exacte en infobulle', async () => {
    await i18n.changeLanguage('fr-FR')
    const { container } = render(
      <>
        <GridValue schema={DATE} value="2026-08-14" settings={RELATIVE} />
        <span>|</span>
        <CompactValue schema={DATE} value="2026-12-13" settings={RELATIVE} />
      </>,
    )
    expect(container.textContent).toBe('il y a 4 mois|dans 12 jours')
    const first = container.querySelector('time')!
    expect(first).toHaveAttribute('title', '14/08/2026')
    expect(first).toHaveAttribute('aria-label', 'il y a 4 mois (14/08/2026)')
  })

  it('critère 3 : en-US, « 4 months ago » ; critère 5 : automatique, la date selon la culture', async () => {
    await i18n.changeLanguage('en-US')
    const { container } = render(
      <>
        <GridValue schema={DATE} value="2026-08-14" settings={RELATIVE} />
        <span>|</span>
        <GridValue schema={DATE} value="2026-08-14" />
      </>,
    )
    expect(container.textContent).toBe('4 months ago|8/14/2026')
  })

  it('valeur illisible : la valeur brute avec un avertissement', async () => {
    await i18n.changeLanguage('fr-FR')
    render(<GridValue schema={DATE} value="hier soir" settings={RELATIVE} />)
    expect(screen.getByRole('img', { name: 'Date illisible : la valeur est montrée telle quelle.' })).toBeInTheDocument()
  })

  it('Inspecteur : « Date relative » proposée pour une date seulement', async () => {
    vi.useRealTimers()
    const model: RefModel = {
      title: 'Revues',
      type: 'object',
      'x-key': ['code'],
      required: ['code'],
      properties: { code: { type: 'string' }, revue: DATE },
    }
    const onSettings = vi.fn()
    function Harness({ name }: { name: string }) {
      const [settings, setSettings] = useState<Record<string, PropertySettings>>({})
      return (
        <ModelInspector
          model={model}
          saved={model}
          name={name}
          readOnly={false}
          onApply={() => undefined}
          onInvalid={() => undefined}
          settings={settings}
          savedSettings={{}}
          onSettings={(next) => {
            setSettings(next)
            onSettings(next)
          }}
        />
      )
    }
    const user = userEvent.setup()
    const code = render(<Harness name="code" />)
    await user.click(screen.getByRole('button', { name: 'Modifier Contrôle de la fiche' }))
    expect(screen.queryByRole('radio', { name: 'Date relative' })).toBeNull()
    code.unmount()
    render(<Harness name="revue" />)
    await user.click(screen.getByRole('button', { name: 'Modifier Contrôle de la fiche' }))
    // Cinq contrôles pour une date : une liste déroulante.
    await user.selectOptions(screen.getByRole('combobox', { name: 'Contrôle de la fiche' }), 'Date relative')
    expect(onSettings).toHaveBeenLastCalledWith({ revue: { controle: { type: 'date_relative' } } })
  })
})
