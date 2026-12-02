import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { useState } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { ModelInspector } from '../referentiels/ModelInspector'
import { ValuesTab } from '../referentiels/ValuesTab'
import type { RefModel } from '../referentiels/modelRules'
import { PropertySheet } from './PropertySheet'
import { sheetUiSchema } from './uischema'
import { CompactValue, GridValue } from './valueKinds'
import type { PropertySettings } from './valueKinds'

// Ticket 06e46d8b : contrôle « Lien (URL) », nouvel onglet ou le même.

const TEXT = { type: 'string' }
const NEW_TAB: PropertySettings = { controle: { type: 'url', onglet: 'nouveau' } }
const SAME_TAB: PropertySettings = { controle: { type: 'url', onglet: 'meme' } }
const DOC = 'https://exemple.org/doc'

afterEach(() => vi.unstubAllGlobals())

describe('Lien (URL) (ticket 06e46d8b)', () => {
  it('critères 1 et 2 : « Ouvrir ↗ », nouvel onglet protégé ou même onglet ; URL en infobulle', () => {
    const fresh = render(<GridValue schema={TEXT} value={DOC} settings={NEW_TAB} />)
    const link = screen.getByRole('link', { name: `Ouvrir ${DOC}` })
    expect(link).toHaveAttribute('href', DOC)
    expect(link).toHaveAttribute('target', '_blank')
    expect(link).toHaveAttribute('rel', 'noopener noreferrer')
    expect(link).toHaveAttribute('title', DOC)
    expect(link).toHaveTextContent('Ouvrir ↗')
    fresh.unmount()
    render(<GridValue schema={TEXT} value={DOC} settings={SAME_TAB} />)
    expect(screen.getByRole('link', { name: `Ouvrir ${DOC}` })).not.toHaveAttribute('target')
  })

  it('critère 3 : un autre schéma, texte non cliquable avec avertissement', () => {
    render(
      <>
        <GridValue schema={TEXT} value="javascript:alert(1)" settings={NEW_TAB} />
        <GridValue schema={TEXT} value="pas une adresse" settings={NEW_TAB} />
      </>,
    )
    expect(screen.queryByRole('link')).toBeNull()
    expect(screen.getAllByRole('img', { name: 'Adresse non cliquable : seules les adresses http et https le sont.' })).toHaveLength(2)
    expect(document.body).toHaveTextContent('javascript:alert(1)')
  })

  it('critères 4 et 6 : `format: uri` sans réglage, lien en nouvel onglet ; automatique sans format, inchangé', () => {
    render(
      <>
        <GridValue schema={{ type: 'string', format: 'uri' }} value={DOC} />
        <GridValue schema={TEXT} value={DOC} />
      </>,
    )
    expect(screen.getAllByRole('link')).toHaveLength(1)
    expect(screen.getByRole('link')).toHaveAttribute('target', '_blank')
    expect(document.body.textContent).toContain(DOC)
  })

  it('critère 5 : dans la table des valeurs, « ↗ » avec l’URL en infobulle ; le clic n’ouvre pas le panneau', async () => {
    const model: RefModel = { title: 'Docs', type: 'object', 'x-key': ['code'], required: ['code'], properties: { code: TEXT, doc: TEXT } }
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify({ values: [{ code: 'a', doc: DOC }], count: 1 })) })),
    )
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <ValuesTab spaceId="s1" branchId="b1" name="docs" model={model} readOnly settings={{ doc: NEW_TAB }} onErrorCount={() => undefined} />
      </QueryClientProvider>,
    )
    const link = await screen.findByRole('link', { name: `Ouvrir ${DOC}` })
    expect(link).toHaveTextContent('↗')
    expect(link).toHaveAttribute('title', DOC)
    const compact = render(<CompactValue schema={TEXT} value="ftp://x" settings={NEW_TAB} />)
    expect(compact.container.querySelector('a')).toBeNull()
  })

  it('fiche éditable : le lien reste cliquable, « Modifier » à côté ; une adresse non cliquable est signalée sans bloquer', async () => {
    const onChange = vi.fn()
    function Sheet() {
      const [data, setData] = useState<Record<string, unknown>>({ doc: DOC })
      return (
        <PropertySheet
          schema={{ type: 'object', properties: { doc: TEXT } }}
          uischema={sheetUiSchema([{ label: null, names: ['doc'] }])}
          data={data}
          saved={{ doc: DOC }}
          readOnly={false}
          label="Fiche"
          settings={{ doc: NEW_TAB }}
          onChange={(next) => {
            setData(next)
            onChange(next)
          }}
        />
      )
    }
    render(<Sheet />)
    expect(screen.getByRole('link', { name: `Ouvrir ${DOC}` }).closest('button')).toBeNull()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Modifier doc' }))
    const input = screen.getByRole('textbox', { name: 'doc' })
    await user.clear(input)
    await user.type(input, 'intranet/doc')
    expect(screen.getByText('Ce n’est pas une adresse http(s) : elle ne sera pas cliquable.')).toBeInTheDocument()
    expect(onChange).toHaveBeenLastCalledWith({ doc: 'intranet/doc' })
  })

  it('Inspecteur : « Lien (URL) » puis « Même onglet », écrits dans le fichier d’extension', async () => {
    const model: RefModel = { title: 'Docs', type: 'object', 'x-key': ['code'], required: ['code'], properties: { code: TEXT, doc: TEXT } }
    const onSettings = vi.fn()
    function Harness() {
      const [settings, setSettings] = useState<Record<string, PropertySettings>>({})
      return (
        <ModelInspector
          model={model}
          saved={model}
          name="doc"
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
    render(<Harness />)
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Modifier Contrôle de la fiche' }))
    await user.click(screen.getByRole('radio', { name: 'Lien (URL)' }))
    expect(onSettings).toHaveBeenLastCalledWith({ doc: { controle: { type: 'url', onglet: 'nouveau' } } })
    await user.click(screen.getByRole('button', { name: 'Modifier Ouvrir dans' }))
    await user.click(screen.getByRole('radio', { name: 'Même onglet' }))
    expect(onSettings).toHaveBeenLastCalledWith({ doc: { controle: { type: 'url', onglet: 'meme' } } })
  })
})
