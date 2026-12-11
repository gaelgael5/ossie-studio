import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { useState } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { CartoKeyPreview, CartoKeyRule } from '../apiClient'
import { NO_KEY_RULE, TypeKeyRule, defaultKeyFormula } from './TypeKeyRule'

// L'éditeur JSLT (Web Component) : un simple champ de saisie, qui montre son catalogue.
vi.mock('../imports/JsltEditor', () => ({
  default: ({
    value,
    onChange,
    ariaLabel,
    readOnly,
    catalogUrl,
  }: {
    value: string
    onChange: (v: string) => void
    ariaLabel: string
    readOnly: boolean
    catalogUrl?: string
  }) => <textarea aria-label={ariaLabel} value={value} readOnly={readOnly} data-catalog={catalogUrl} onChange={(e) => onChange(e.target.value)} />,
}))

const BASE = '/api/spaces/s1/branches/b1/cartographie'
const DEFAULT_FLX = 'upper(slugify(concat([get(type(), "trigram"), "-", padleft(sequence("flx"), 5, "0")])))'
const SOURCE_RULE = 'upper(slugify(concat([get(object($.source, null), "trigram"), "-", padleft(sequence("flx"), 5, "0")])))'

function setup(
  options: {
    initial?: CartoKeyRule
    readOnly?: boolean
    trigram?: string
    problems?: { code: string; detail: string }[]
    preview?: (body: { formula?: string; key?: string }) => CartoKeyPreview
  } = {},
) {
  const calls: { method: string; path: string; body?: string }[] = []
  const changes: CartoKeyRule[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body as string | undefined })
      let body: unknown = {}
      if (path === `${BASE}/objets`)
        body = {
          readonly: false,
          objects: [
            { key: 'FLX-COMMANDES', type: 'flux', ref: 'flux/FLX-COMMANDES', name: 'Commandes' },
            { key: 'APP-X', type: 'application', ref: 'application/APP-X', name: 'Autre type' },
          ],
        }
      else if (path === `${BASE}/types/flux/identifiant/apercu`) {
        const sent = JSON.parse(String(init?.body)) as { formula?: string; key?: string }
        body = options.preview
          ? options.preview(sent)
          : { key: 'FLX-00000', key_valid: true, preview_number: '0', error: null }
      }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  function Host() {
    const [value, setValue] = useState(options.initial ?? NO_KEY_RULE)
    return (
      <TypeKeyRule
        spaceId="s1"
        branchId="b1"
        slug="flux"
        trigram={options.trigram ?? 'FLX'}
        value={value}
        onChange={(next) => {
          changes.push(next)
          setValue(next)
        }}
        readOnly={options.readOnly ?? false}
        problems={options.problems ?? []}
      />
    )
  }
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <Host />
    </QueryClientProvider>,
  )
  return { calls, changes }
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('Identifiant généré — réglage dans la fiche d’un type (ticket 7734ac1c)', () => {
  it('formule par défaut : trigramme du type, compteur du trigramme en minuscules, cinq chiffres', () => {
    expect(defaultKeyFormula('FLX', 'flux')).toBe(DEFAULT_FLX)
    // Sans trigramme : le compteur prend le nom du type.
    expect(defaultKeyFormula('', 'flux-applicatif')).toContain('sequence("flux-applicatif")')
  })

  it('critère 1 : activer la case sur un type sans règle préremplit la formule par défaut', async () => {
    const { changes } = setup()
    const user = userEvent.setup()
    expect(screen.queryByRole('textbox', { name: 'Formule de la clé' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('checkbox', { name: 'Calculer la clé des nouveaux objets par une règle' }))
    expect(changes.at(-1)).toEqual({ actif: true, formule: DEFAULT_FLX })
    const editor = await screen.findByRole('textbox', { name: 'Formule de la clé' })
    expect(editor).toHaveValue(DEFAULT_FLX)
    // L'éditeur propose sequence, object et type.
    expect(editor).toHaveAttribute('data-catalog', '/api/jslt-functions/identifiants')
  })

  it('critère 2 : tester avec un objet existant affiche la clé et le numéro fictif, par l’aperçu', async () => {
    const { calls } = setup({ initial: { actif: true, formule: DEFAULT_FLX } })
    const user = userEvent.setup()
    const select = screen.getByRole('combobox', { name: 'Objet pour le test' })
    await screen.findByRole('option', { name: 'FLX-COMMANDES — Commandes' })
    // Seuls les objets du type sont proposés.
    expect(screen.queryByRole('option', { name: 'APP-X — Autre type' })).not.toBeInTheDocument()
    await user.selectOptions(select, 'FLX-COMMANDES')
    await user.click(screen.getByRole('button', { name: 'Tester' }))
    const result = await screen.findByRole('status')
    expect(result).toHaveTextContent('Clé calculée : FLX-00000')
    expect(result).toHaveTextContent('Le test ne consomme aucun numéro : 0 remplace chaque numéro tiré.')
    const sent = calls.filter((c) => c.path.endsWith('/identifiant/apercu'))
    expect(sent).toHaveLength(1)
    expect(sent[0].method).toBe('POST')
    expect(JSON.parse(sent[0].body!)).toEqual({ formula: DEFAULT_FLX, key: 'FLX-COMMANDES' })
  })

  it('critère 3 : avec une source sans trigram, l’erreur le dit', async () => {
    setup({
      initial: { actif: true, formule: SOURCE_RULE },
      preview: () => ({
        key: null,
        key_valid: false,
        preview_number: '0',
        error: { code: 'key_rule_property_missing', detail: 'trigram (application/VITRINE)', message: 'propriété absente ou vide : trigram' },
      }),
    })
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Tester' }))
    expect(await screen.findByRole('status')).toHaveTextContent('propriété absente ou vide : trigram (application/VITRINE)')
  })

  it('type sans trigramme : le test le dit et propose de saisir le trigramme du type', async () => {
    setup({
      trigram: '',
      initial: { actif: true, formule: defaultKeyFormula('', 'flux') },
      preview: () => ({
        key: null,
        key_valid: false,
        preview_number: '0',
        error: { code: 'key_rule_type_trigram_missing', detail: 'flux', message: '' },
      }),
    })
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Tester' }))
    const status = await screen.findByRole('status')
    expect(status).toHaveTextContent('le type flux n’a pas de trigramme')
    expect(status).toHaveTextContent('Saisissez le trigramme du type, plus haut dans ce Résumé, puis enregistrez.')
  })

  it('critère 4 : le refus de la formule s’affiche sous le champ', () => {
    setup({
      initial: { actif: true, formule: 'concat([' },
      problems: [{ code: 'key_rule_syntax', detail: 'fin inattendue (ligne 1, colonne 9)' }],
    })
    expect(screen.getByRole('alert')).toHaveTextContent('la formule ne s’analyse pas : fin inattendue (ligne 1, colonne 9)')
  })

  it('critère 5 : désactiver puis réactiver retrouve la formule saisie, pas la formule par défaut', async () => {
    const { changes } = setup({ initial: { actif: true, formule: SOURCE_RULE } })
    const user = userEvent.setup()
    const box = screen.getByRole('checkbox', { name: 'Calculer la clé des nouveaux objets par une règle' })
    await user.click(box)
    expect(changes.at(-1)).toEqual({ actif: false, formule: SOURCE_RULE })
    // Désactivée, la formule reste visible.
    expect(screen.getByRole('textbox', { name: 'Formule de la clé' })).toHaveValue(SOURCE_RULE)
    await user.click(box)
    expect(changes.at(-1)).toEqual({ actif: true, formule: SOURCE_RULE })
  })

  it('critère 7 : sans le droit de modifier le type, le réglage est en lecture seule (le test reste permis)', async () => {
    const { changes } = setup({ readOnly: true, initial: { actif: true, formule: DEFAULT_FLX } })
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument()
    expect(screen.getByText('Calculer la clé des nouveaux objets par une règle : Oui')).toBeInTheDocument()
    expect(screen.getByRole('textbox', { name: 'Formule de la clé' })).toHaveAttribute('readonly')
    await userEvent.setup().click(screen.getByRole('button', { name: 'Tester' }))
    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('FLX-00000'))
    expect(changes).toEqual([])
  })
})
