import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { ModelInspector } from '../referentiels/ModelInspector'
import { ValuesTab } from '../referentiels/ValuesTab'
import type { RefModel } from '../referentiels/modelRules'
import { PropertySheet } from './PropertySheet'
import { sheetUiSchema } from './uischema'
import { isSvgPath } from './svgPathKind'
import { CompactValue, kindKeyOf } from './valueKinds'

// Ticket 95fec2d9 : le genre « tracé SVG » (format svg-path).

const CHECK = 'M9 16.2 4.8 12l-1.4 1.4L9 19 21 7l-1.4-1.4z'

function iconsModel(svg: Record<string, unknown>): RefModel {
  return {
    title: 'Icônes',
    type: 'object',
    'x-key': ['code'],
    required: ['code'],
    properties: { code: { type: 'string' }, svg },
  }
}

const ICONS = iconsModel({ type: 'string', format: 'svg-path' })

function paths(container: Element): string[] {
  return Array.from(container.querySelectorAll('svg path')).map((p) => p.getAttribute('d') ?? '')
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('Genre « tracé SVG » (ticket 95fec2d9)', () => {
  it('un tracé lisible : commandes de tracé et nombres seulement', () => {
    expect(isSvgPath(CHECK)).toBe(true)
    expect(isSvgPath('m0 0h24v24H0z')).toBe(true)
    expect(isSvgPath('<svg onload="x()"/>')).toBe(false)
    expect(isSvgPath('M 0 0 url(#x)')).toBe(false)
    expect(isSvgPath('M')).toBe(false)
    expect(isSvgPath(12)).toBe(false)
    expect(kindKeyOf({ type: 'string', format: 'svg-path' })).toBe('svg-path')
  })

  it('liste : l’icône 20×20, le tracé en infobulle', () => {
    const { container } = render(<CompactValue schema={{ type: 'string', format: 'svg-path' }} value={CHECK} />)
    expect(container.querySelector('.pv-svg')).toHaveAttribute('title', CHECK)
    expect(container.querySelector('svg')).toHaveAttribute('width', '20')
    expect(paths(container)).toEqual([CHECK])
  })

  it('tracé invalide : icône vide et avertissement, sans erreur', () => {
    const { container } = render(<CompactValue schema={{ type: 'string', format: 'svg-path' }} value="<script>" />)
    expect(paths(container)).toEqual([])
    expect(screen.getByRole('img', { name: 'Tracé SVG invalide' })).toBeInTheDocument()
  })

  it('fiche : l’icône 24×24 puis le tracé ; l’édition montre l’aperçu, mis à jour à la frappe', async () => {
    const onChange = vi.fn()
    const { container } = render(
      <PropertySheet
        schema={ICONS}
        uischema={sheetUiSchema([{ label: null, names: ['code', 'svg'] }])}
        data={{ code: 'ok', svg: CHECK }}
        saved={{ code: 'ok', svg: CHECK }}
        readOnly={false}
        label="Valeur"
        onChange={onChange}
      />,
    )
    const grid = container.querySelector('.pv-svg-grid')!
    expect(grid.querySelector('svg')).toHaveAttribute('width', '24')
    expect(grid).toHaveTextContent(CHECK)
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Modifier svg' }))
    const input = screen.getByRole('textbox', { name: 'svg' })
    expect(paths(container.querySelector('.pv-svg-edit')!)).toEqual([CHECK])
    await user.clear(input)
    await user.type(input, 'M0 0h24v24H0z')
    expect(paths(container.querySelector('.pv-svg-edit')!)).toEqual(['M0 0h24v24H0z'])
  })

  it('table des valeurs d’un référentiel : les icônes dans la colonne', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve({
          ok: true,
          status: 200,
          text: () => Promise.resolve(JSON.stringify({ values: [{ code: 'ok', svg: CHECK }], count: 1 })),
        }),
      ),
    )
    const { container } = render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <ValuesTab spaceId="s1" branchId="b1" name="icones" model={ICONS} readOnly onErrorCount={() => undefined} />
      </QueryClientProvider>,
    )
    await screen.findByText('ok')
    expect(container.querySelector('td .pv-svg')).toHaveAttribute('title', CHECK)
    expect(paths(container.querySelector('table')!)).toEqual([CHECK])
  })

  it('Inspecteur : « Affichage » écrit puis retire `format: svg-path`', async () => {
    const onApply = vi.fn()
    const plain = iconsModel({ type: 'string' })
    const { rerender } = render(
      <ModelInspector model={plain} saved={plain} name="svg" readOnly={false} onApply={onApply} onInvalid={() => undefined} />,
    )
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Modifier Affichage' }))
    await user.click(screen.getByRole('radio', { name: 'Icône (tracé SVG)' }))
    const next = onApply.mock.calls.at(-1)![0] as RefModel
    expect((next.properties as Record<string, Record<string, unknown>>).svg).toEqual({ type: 'string', format: 'svg-path' })

    rerender(<ModelInspector model={ICONS} saved={ICONS} name="svg" readOnly={false} onApply={onApply} onInvalid={() => undefined} />)
    await user.click(screen.getByRole('button', { name: 'Modifier Affichage' }))
    await user.click(screen.getByRole('radio', { name: 'Texte' }))
    const back = onApply.mock.calls.at(-1)![0] as RefModel
    expect((back.properties as Record<string, Record<string, unknown>>).svg).toEqual({ type: 'string' })
  })
})
