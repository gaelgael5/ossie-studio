import { fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { useState } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { FoldedProperties } from '../cartographie/FoldedProperties'
import { ValuesTab } from '../referentiels/ValuesTab'
import type { RefModel } from '../referentiels/modelRules'
import { PropertySheet } from './PropertySheet'
import { sheetUiSchema } from './uischema'
import { CompactValue, GridValue, kindKeyOf } from './valueKinds'
import type { PropertySettings } from './valueKinds'

// Ticket 3d47f578 : une propriété réglée en jauge à traits, affichée et éditée dans les
// grilles, en traits réduits dans les listes.

const RISK: PropertySettings = { controle: { type: 'jauge', coloration: 'risque' } }
const BETTER: PropertySettings = { controle: { type: 'jauge', coloration: 'amelioration' } }
const SCALE = { type: 'integer', minimum: 1, maximum: 5 }

function bars(container: Element) {
  const all = Array.from(container.querySelectorAll('.pv-gauge-bar'))
  return { total: all.length, on: all.filter((b) => b.classList.contains('on')).length }
}

function position(container: Element): string {
  return (container.querySelector('.pv-gauge-bars') as HTMLElement).style.getPropertyValue('--gauge-t')
}

function Sheet({
  value,
  required = false,
  onChange,
}: {
  value: unknown
  required?: boolean
  onChange: (next: Record<string, unknown>) => void
}) {
  const [data, setData] = useState<Record<string, unknown>>({ criticite: value })
  return (
    <PropertySheet
      schema={{ type: 'object', properties: { criticite: SCALE }, ...(required ? { required: ['criticite'] } : {}) }}
      uischema={sheetUiSchema([{ label: null, names: ['criticite'] }])}
      data={data}
      saved={{ criticite: value }}
      readOnly={false}
      label="Fiche"
      settings={{ criticite: RISK }}
      onChange={(next) => {
        setData(next)
        onChange(next)
      }}
    />
  )
}

afterEach(() => vi.unstubAllGlobals())

describe('Jauge à traits : affichage et édition (ticket 3d47f578)', () => {
  it('critères 1 et 2 : couleur selon la position et la coloration, « 2/5 »', () => {
    const two = render(<GridValue schema={SCALE} value={2} settings={RISK} />)
    expect(bars(two.container)).toEqual({ total: 5, on: 2 })
    expect(two.container).toHaveTextContent('2/5')
    expect(position(two.container)).toBe('0.25')
    two.unmount()
    const five = render(<GridValue schema={SCALE} value={5} settings={RISK} />)
    expect(bars(five.container)).toEqual({ total: 5, on: 5 })
    expect(position(five.container)).toBe('1')
    five.unmount()
    const better = render(<GridValue schema={SCALE} value={5} settings={BETTER} />)
    expect(position(better.container)).toBe('0')
  })

  it('critère 5 : valeur hors échelle, traits gris et valeur avec avertissement ; sans valeur, « — »', () => {
    const out = render(<GridValue schema={SCALE} value={7} settings={RISK} />)
    expect(bars(out.container)).toEqual({ total: 5, on: 0 })
    expect(out.container).toHaveTextContent('7')
    expect(screen.getByRole('img', { name: 'Valeur hors de l’échelle 1–5' })).toBeInTheDocument()
    out.unmount()
    const { container } = render(<Sheet value={undefined} onChange={() => undefined} />)
    expect(bars(container)).toEqual({ total: 5, on: 0 })
    expect(container).toHaveTextContent('—')
  })

  it('critère 3 : clic sur le 4ᵉ trait, la valeur vaut 4 ; survol en aperçu', async () => {
    const onChange = vi.fn()
    const { container } = render(<Sheet value={2} onChange={onChange} />)
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Modifier criticite' }))
    const slider = screen.getByRole('slider', { name: 'criticite' })
    expect(slider).toHaveAttribute('aria-valuenow', '2')
    const hits = container.querySelectorAll('.pv-gauge-hit')
    fireEvent.mouseEnter(hits[2])
    expect(container.querySelector('.pv-gauge-bars')).toHaveClass('previewing')
    await user.click(hits[3])
    expect(onChange).toHaveBeenLastCalledWith({ criticite: 4 })
    expect(slider).toHaveAttribute('aria-valuenow', '4')
  })

  it('critère 4 : → sur 5 reste 5, Début / Fin ; × efface une propriété facultative', async () => {
    const onChange = vi.fn()
    render(<Sheet value={5} onChange={onChange} />)
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Modifier criticite' }))
    const slider = screen.getByRole('slider', { name: 'criticite' })
    await user.keyboard('{ArrowRight}')
    expect(slider).toHaveAttribute('aria-valuenow', '5')
    await user.keyboard('{Home}')
    expect(onChange).toHaveBeenLastCalledWith({ criticite: 1 })
    await user.keyboard('{ArrowRight}')
    expect(onChange).toHaveBeenLastCalledWith({ criticite: 2 })
    await user.click(screen.getByRole('button', { name: 'Effacer la valeur' }))
    expect(onChange).toHaveBeenLastCalledWith({})
  })

  it('obligatoire : pas de bouton pour effacer', async () => {
    render(<Sheet value={3} required onChange={() => undefined} />)
    await userEvent.setup().click(screen.getByRole('button', { name: 'Modifier criticite' }))
    expect(screen.getByRole('slider', { name: 'criticite' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Effacer la valeur' })).not.toBeInTheDocument()
  })

  it('critère 7 : contrôle Automatique, rendu inchangé ; jauge mal réglée, contrôle déduit', () => {
    expect(kindKeyOf(SCALE, RISK)).toBe('jauge')
    expect(kindKeyOf(SCALE, {})).not.toBe('jauge')
    expect(kindKeyOf({ type: 'integer', minimum: 1 }, RISK)).toBe('number')
    const { container } = render(<CompactValue schema={{ type: 'integer' }} value={2} settings={RISK} />)
    expect(container.textContent).toBe('2')
  })

  it('critère 6 : fiche d’un objet de carto (sections) et table des valeurs d’un référentiel', async () => {
    const fiche = render(
      <FoldedProperties
        schema={{ type: 'object', properties: { criticite: SCALE } }}
        values={{ criticite: 3 }}
        opened={[]}
        readOnly
        problems={new Map()}
        onChange={() => undefined}
        onOpen={() => undefined}
        settings={{ criticite: RISK }}
      />,
    )
    expect(bars(fiche.container)).toEqual({ total: 5, on: 3 })
    fiche.unmount()

    const model: RefModel = { title: 'Notes', type: 'object', 'x-key': ['code'], required: ['code'], properties: { code: { type: 'string' }, note: SCALE } }
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify({ values: [{ code: 'a', note: 4 }], count: 1 })) }),
      ),
    )
    const { container } = render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <ValuesTab spaceId="s1" branchId="b1" name="notes" model={model} readOnly settings={{ note: RISK }} onErrorCount={() => undefined} />
      </QueryClientProvider>,
    )
    await screen.findByText('a')
    expect(container.querySelector('td .pv-gauge.compact')).toHaveTextContent('4/5')
    expect(bars(container.querySelector('td .pv-gauge')!)).toEqual({ total: 5, on: 4 })
  })
})
