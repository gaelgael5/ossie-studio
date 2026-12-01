import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { useState } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { ModelInspector } from '../referentiels/ModelInspector'
import { ValuesTab } from '../referentiels/ValuesTab'
import type { RefModel } from '../referentiels/modelRules'
import { DisplayIcons } from './display'
import type { DisplaySource } from './DisplaySettingsDialog'
import { CompactValue, GridValue, kindKeyOf } from './valueKinds'
import type { PropertySettings } from './valueKinds'

// Ticket 1341837e : « Personnaliser l'affichage » ouvert aux propriétés à liste de
// valeurs (énumération), aussi sur les modèles de référentiels ; rendu « icône + texte »
// dans les grilles et les listes.

const ICONS = { alerte: { label: 'Alerte', svg: 'M1 1h22v22H1z' }, valide: { label: 'Validé', svg: 'M2 2h4' } }
const STATUT = { type: 'string', enum: ['actif', 'obsolete', 'en_projet'] }
const RED: PropertySettings = { affichage: { valeurs: { obsolete: { icone: 'alerte', couleur: '#c62828' } } } }

const MODEL: RefModel = {
  title: 'Applications',
  type: 'object',
  'x-key': ['code'],
  required: ['code'],
  properties: { code: { type: 'string' }, statut: STATUT },
}

afterEach(() => vi.unstubAllGlobals())

describe('Affichage par valeur d’une énumération (ticket 1341837e)', () => {
  it('critère 1 : l’icône rouge devant la valeur ; sans règle, le texte seul', () => {
    expect(kindKeyOf(STATUT, RED)).toBe('affichage')
    expect(kindKeyOf({ type: 'string' }, RED)).not.toBe('affichage')
    render(
      <DisplayIcons icons={ICONS}>
        <GridValue schema={STATUT} value="obsolete" settings={RED} />
        <span>|</span>
        <GridValue schema={STATUT} value="actif" settings={RED} />
      </DisplayIcons>,
    )
    const icon = screen.getByRole('img', { name: 'Alerte' })
    expect(icon).toHaveAttribute('fill', '#c62828')
    expect(icon.querySelector('path')).toHaveAttribute('d', 'M1 1h22v22H1z')
    expect(icon.parentElement).toHaveTextContent('obsolete')
    expect(document.body.textContent).toContain('|actif')
  })

  it('une liste à valeurs énumérées : une icône par valeur réglée ; icône disparue : le texte', () => {
    const tags = { type: 'array', items: STATUT }
    render(
      <DisplayIcons icons={{}}>
        <CompactValue schema={tags} value={['obsolete', 'actif']} settings={RED} />
      </DisplayIcons>,
    )
    expect(screen.queryByRole('img')).toBeNull()
    expect(document.body.textContent).toBe('obsoleteactif')
  })

  it('critère 2 : même rendu dans la table des valeurs d’un référentiel', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify({ values: [{ code: 'a', statut: 'obsolete' }], count: 1 })) }),
      ),
    )
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <DisplayIcons icons={ICONS}>
          <ValuesTab spaceId="s1" branchId="b1" name="apps" model={MODEL} readOnly settings={{ statut: RED }} onErrorCount={() => undefined} />
        </DisplayIcons>
      </QueryClientProvider>,
    )
    const icon = await screen.findByRole('img', { name: 'Alerte' })
    expect(icon.closest('td')).toHaveTextContent('obsolete')
  })
})

const SOURCE: DisplaySource = {
  icons: Object.entries(ICONS).map(([code, i]) => ({ code, ...i })),
  canCreateIcons: true,
}

function Harness({ name, onSettings }: { name: string; onSettings: (next: Record<string, PropertySettings>) => void }) {
  const [settings, setSettings] = useState<Record<string, PropertySettings>>({})
  return (
    <ModelInspector
      model={MODEL}
      saved={MODEL}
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
      display={SOURCE}
    />
  )
}

describe('« Personnaliser l’affichage » dans l’onglet Modèle d’un référentiel (ticket 1341837e)', () => {
  it('critère 3 : pas de bouton pour un texte sans énumération', () => {
    render(<Harness name="code" onSettings={() => undefined} />)
    expect(screen.queryByRole('button', { name: 'Personnaliser l’affichage' })).toBeNull()
  })

  it('critère 2 : une ligne par valeur de l’énumération ; « Appliquer » règle la propriété en mémoire', async () => {
    const onSettings = vi.fn()
    render(<Harness name="statut" onSettings={onSettings} />)
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Personnaliser l’affichage' }))
    const dialog = screen.getByRole('dialog', { name: 'Affichage de « statut »' })
    expect(within(dialog).getAllByRole('row').slice(1).map((r) => r.querySelector('.mono')?.textContent)).toEqual(['actif', 'obsolete', 'en_projet'])
    await user.click(within(dialog).getByRole('button', { name: 'Icône de obsolete' }))
    await user.click(within(dialog).getByRole('option', { name: 'Alerte' }))
    await user.click(within(dialog).getByRole('button', { name: 'Appliquer' }))
    expect(onSettings).toHaveBeenLastCalledWith({ statut: { affichage: { valeurs: { obsolete: { icone: 'alerte', couleur: '#2563eb' } } } } })
  })
})
