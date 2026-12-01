import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { useState } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { ModelInspector } from '../referentiels/ModelInspector'
import { ValuesTab } from '../referentiels/ValuesTab'
import type { RefModel } from '../referentiels/modelRules'
import { resolveTemplate, templatePaths } from './linkKind'
import { PropertySheet } from './PropertySheet'
import { sheetUiSchema } from './uischema'
import type { PropertySettings } from './valueKinds'

// Ticket 04b3b489 : contrôle « Lien par gabarit », URL construite avec les valeurs de l'objet.

const TEMPLATE = 'https://outil.exemple/{$.espace}/browse/{$.ticket}'
const LINK: PropertySettings = { controle: { type: 'url_gabarit', gabarit: TEMPLATE, onglet: 'nouveau' } }
const MODEL: RefModel = {
  title: 'Tickets',
  type: 'object',
  'x-key': ['ticket'],
  required: ['ticket'],
  properties: { ticket: { type: 'string' }, espace: { type: 'string' }, contact: { type: 'object', properties: { equipe: { type: 'string' } } } },
}

function Sheet({ data, settings = LINK, base }: { data: Record<string, unknown>; settings?: PropertySettings; base?: Record<string, unknown> }) {
  return (
    <PropertySheet
      schema={MODEL}
      uischema={sheetUiSchema([{ label: null, names: ['ticket'] }])}
      data={data}
      saved={data}
      readOnly
      label="Fiche"
      settings={{ ticket: settings }}
      base={base}
      onChange={() => undefined}
    />
  )
}

afterEach(() => vi.unstubAllGlobals())

describe('Lien par gabarit (ticket 04b3b489)', () => {
  it('syntaxe et résolution : valeurs encodées, chemins imbriqués', () => {
    expect(templatePaths(TEMPLATE)).toEqual(['espace', 'ticket'])
    expect(templatePaths('https://x/{$.ticket')).toBeNull()
    expect(resolveTemplate(TEMPLATE, { espace: 'R&D', ticket: 'ABC-12' })).toEqual({ url: 'https://outil.exemple/R%26D/browse/ABC-12' })
    expect(resolveTemplate('https://x/{$.contact.equipe}', { contact: { equipe: 'web' } })).toEqual({ url: 'https://x/web' })
    expect(resolveTemplate(TEMPLATE, { ticket: 'A' })).toEqual({ missing: '$.espace', complex: false })
    expect(resolveTemplate('https://x/{$.contact}', { contact: { equipe: 'web' } })).toEqual({ missing: '$.contact', complex: true })
  })

  it('critères 1 et 2 : la valeur puis « Ouvrir ↗ » vers l’adresse construite', () => {
    render(<Sheet data={{ ticket: 'ABC-12', espace: 'R&D' }} />)
    expect(screen.getByText('ABC-12')).toBeInTheDocument()
    const link = screen.getByRole('link', { name: 'Ouvrir https://outil.exemple/R%26D/browse/ABC-12' })
    expect(link).toHaveAttribute('href', 'https://outil.exemple/R%26D/browse/ABC-12')
    expect(link).toHaveAttribute('target', '_blank')
  })

  it('la clé d’un objet de carto sous {$.cle}', () => {
    const settings = { controle: { type: 'url_gabarit', gabarit: 'https://x/{$.cle}/{$.contact.equipe}' } }
    render(<Sheet data={{ ticket: 'T1', contact: { equipe: 'web' } }} settings={settings} base={{ cle: 'APP-1' }} />)
    expect(screen.getByRole('link')).toHaveAttribute('href', 'https://x/APP-1/web')
  })

  it('critère 3 : `espace` vide, la valeur non cliquable avec « Lien incomplet »', () => {
    render(<Sheet data={{ ticket: 'ABC-12', espace: '' }} />)
    expect(screen.queryByRole('link')).toBeNull()
    expect(screen.getByText('ABC-12')).toHaveAttribute('title', 'Lien incomplet : $.espace manquant')
  })

  it('critère 6 : dans la table des valeurs d’un référentiel, la valeur puis « ↗ »', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify({ values: [{ ticket: 'ABC-12', espace: 'web' }], count: 1 })) }),
      ),
    )
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <ValuesTab spaceId="s1" branchId="b1" name="tickets" model={MODEL} readOnly settings={{ ticket: LINK }} onErrorCount={() => undefined} />
      </QueryClientProvider>,
    )
    const link = await screen.findByRole('link', { name: 'Ouvrir https://outil.exemple/web/browse/ABC-12' })
    expect(link).toHaveTextContent('↗')
  })

  it('Inspecteur : gabarit refusé sur place (schéma, champ inconnu), puis aperçu et réglage écrit', async () => {
    const onSettings = vi.fn()
    function Harness() {
      const [settings, setSettings] = useState<Record<string, PropertySettings>>({})
      return (
        <ModelInspector
          model={MODEL}
          saved={MODEL}
          name="ticket"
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
    await user.click(screen.getByRole('radio', { name: 'Lien par gabarit' }))
    expect(screen.getByText('Le gabarit est vide.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Modifier Gabarit' }))
    const field = screen.getByRole('textbox', { name: 'Gabarit' })
    await user.type(field, 'ftp://x{Enter}')
    expect(screen.getByText('Le gabarit doit commencer par http:// ou https://.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Modifier Gabarit' }))
    await user.clear(screen.getByRole('textbox', { name: 'Gabarit' }))
    await user.type(screen.getByRole('textbox', { name: 'Gabarit' }), 'https://x/{{$.inconnu}{Enter}')
    expect(screen.getByText('$.inconnu n’est pas un champ de l’objet.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Modifier Gabarit' }))
    await user.clear(screen.getByRole('textbox', { name: 'Gabarit' }))
    await user.type(screen.getByRole('textbox', { name: 'Gabarit' }), 'https://outil.exemple/{{$.espace}/browse/{{$.ticket}{Enter}')
    expect(onSettings).toHaveBeenLastCalledWith({ ticket: { controle: { type: 'url_gabarit', gabarit: TEMPLATE, onglet: 'nouveau' } } })
    expect(screen.getByText('https://outil.exemple/espace/browse/ticket')).toBeInTheDocument()
  })
})
