import { useState } from 'react'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { PropertySheet, sheetPath } from './PropertySheet'
import { controlOf } from './controls'
import { sectionsOf, sheetUiSchema } from './uischema'

// BlockNote est remplacé par un champ texte, comme dans les tests de la cartographie.
vi.mock('../components/MarkdownEditor', async () => {
  const { useEffect, useRef } = await import('react')
  return {
    default: function FakeEditor({ initial, onReady, onChange, label, editable = true }: { initial: string; onReady: (h: { getMarkdown: () => string }) => void; onChange?: (markdown: string) => void; label: string; editable?: boolean }) {
      const ref = useRef<HTMLTextAreaElement>(null)
      useEffect(() => {
        onReady({ getMarkdown: () => ref.current?.value ?? '' })
      }, [onReady])
      return <textarea ref={ref} aria-label={`éditeur ${label}`} defaultValue={initial} readOnly={!editable} onChange={(e) => onChange?.(e.target.value)} />
    },
  }
})

const SCHEMA = {
  type: 'object',
  required: ['type_d_application'],
  additionalProperties: false,
  properties: {
    type_d_application: { type: 'string', enum: ['web', 'mobile', 'batch'] },
    technologie: { type: 'string', enum: ['java', 'dotnet', 'python', 'go', 'node', 'php'] },
    criticite: { type: 'integer', minimum: 1, maximum: 5 },
    perimetres: { type: 'array', items: { type: 'string' } },
    statut_archive: { type: 'boolean' },
    date_de_debut: { type: 'string', format: 'date' },
    responsable: { type: 'string' },
    code: { type: 'string', maxLength: 3 },
  },
}
const CATEGORIES = {
  categories: [
    { slug: 'metier', label: 'Métier' },
    { slug: 'technique', label: 'Technique' },
  ],
  properties: { criticite: 'metier', technologie: 'technique', type_d_application: 'technique' },
}
const SAVED = { type_d_application: 'web', technologie: 'java', criticite: 4, statut_archive: false }

function Sheet({ readOnly = false, onValues }: { readOnly?: boolean; onValues?: (v: Record<string, unknown>) => void }) {
  const [data, setData] = useState<Record<string, unknown>>(SAVED)
  const [errors, setErrors] = useState<string[]>([])
  const uischema = sheetUiSchema(sectionsOf(SCHEMA, CATEGORIES, null, 'Sans catégorie'))
  return (
    <>
      <PropertySheet
        schema={SCHEMA}
        uischema={uischema}
        data={data}
        saved={SAVED}
        readOnly={readOnly}
        label="Fiche"
        onChange={(next) => {
          setData(next)
          onValues?.(next)
        }}
        onErrors={(paths) => setErrors([...paths])}
      />
      <output aria-label="erreurs">{errors.join(',')}</output>
    </>
  )
}

describe('contrôle déduit du schéma', () => {
  it('suit les règles de l’epic', () => {
    expect(controlOf(SCHEMA.properties.type_d_application)).toBe('segmented')
    expect(controlOf(SCHEMA.properties.technologie)).toBe('select')
    expect(controlOf(SCHEMA.properties.criticite)).toBe('scale')
    expect(controlOf({ type: 'integer', minimum: 1, maximum: 50 })).toBe('number')
    expect(controlOf(SCHEMA.properties.perimetres)).toBe('chips')
    expect(controlOf(SCHEMA.properties.statut_archive)).toBe('switch')
    expect(controlOf(SCHEMA.properties.date_de_debut)).toBe('date')
    expect(controlOf({ type: 'string', format: 'color' })).toBe('color')
    expect(controlOf({ type: 'string', maxLength: 2000 })).toBe('textarea')
    expect(controlOf({ type: 'array', items: { type: 'object' } })).toBe('objectList')
  })

  it('range les propriétés par catégorie, « Sans catégorie » en dernier', () => {
    const sections = sectionsOf(SCHEMA, CATEGORIES, null, 'Sans catégorie')
    expect(sections.map((s) => s.label)).toEqual(['Métier', 'Technique', 'Sans catégorie'])
    expect(sections[1].names).toEqual(['type_d_application', 'technologie'])
    expect(sectionsOf(SCHEMA, null, ['criticite'], 'x')).toEqual([{ label: null, names: ['criticite'] }])
    // Les attributs ArchiMate ouvrent la fiche dans leur propre section.
    const withAttribute = { ...SCHEMA, properties: { acces: { type: 'string', 'x-archimate': true }, ...SCHEMA.properties } }
    const archimate = sectionsOf(withAttribute, CATEGORIES, null, 'Sans catégorie', 'Attributs ArchiMate')
    expect(archimate.map((s) => s.label)).toEqual(['Attributs ArchiMate', 'Métier', 'Technique', 'Sans catégorie'])
    expect(archimate[0].names).toEqual(['acces'])
    expect(sectionsOf(withAttribute, null, null, 'Sans catégorie', 'Attributs ArchiMate').map((s) => s.label)).toEqual([
      'Attributs ArchiMate',
      'Sans catégorie',
    ])
  })

  it('lit les chemins de champ du serveur', () => {
    expect(sheetPath('paliers[2] › reduction_pct')).toBe('paliers.2.reduction_pct')
    expect(sheetPath('criticite')).toBe('criticite')
  })
})

describe('fiche en lecture d’abord', () => {
  it('montre les valeurs en lecture, rangées en sections', () => {
    render(<Sheet />)
    const sections = screen.getAllByRole('region').map((r) => r.getAttribute('aria-label'))
    expect(sections).toEqual(['Métier', 'Technique', 'Sans catégorie'])
    expect(screen.getByRole('button', { name: 'Modifier criticite' })).toHaveTextContent('4 / 5')
    expect(screen.getByRole('button', { name: 'Modifier statut_archive' })).toHaveTextContent('Non')
    expect(screen.getByRole('button', { name: 'Modifier responsable' })).toHaveTextContent('—')
    expect(screen.queryByRole('textbox')).toBeNull()
  })

  it('ouvre le bon contrôle sur la seule ligne cliquée', async () => {
    const user = userEvent.setup()
    render(<Sheet />)
    await user.click(screen.getByRole('button', { name: 'Modifier type_d_application' }))
    const group = screen.getByRole('radiogroup', { name: 'type_d_application' })
    expect(within(group).getAllByRole('radio').map((r) => r.textContent)).toEqual(['web', 'mobile', 'batch'])
    await user.click(within(group).getByRole('radio', { name: 'mobile' }))
    // Un choix valide la ligne, qui se referme et porte le trait « modifiée ».
    const value = screen.getByRole('button', { name: 'Modifier type_d_application' })
    expect(value).toHaveTextContent('mobile')
    expect(value.closest('.pg-row')).toHaveClass('modified')
    await user.click(screen.getByRole('button', { name: 'Modifier technologie' }))
    expect(screen.getByRole('combobox', { name: 'technologie' })).toBeInTheDocument()
  })

  it('échelle, interrupteur et pastilles', async () => {
    const user = userEvent.setup()
    let last: Record<string, unknown> = {}
    render(<Sheet onValues={(v) => (last = v)} />)
    await user.click(screen.getByRole('button', { name: 'Modifier criticite' }))
    await user.click(screen.getByRole('radio', { name: '2' }))
    await waitFor(() => expect(last.criticite).toBe(2))
    await user.click(screen.getByRole('button', { name: 'Modifier statut_archive' }))
    await user.click(screen.getByRole('switch', { name: 'statut_archive' }))
    await waitFor(() => expect(last.statut_archive).toBe(true))
    await user.click(screen.getByRole('button', { name: 'Modifier perimetres' }))
    await user.type(screen.getByRole('textbox', { name: 'Ajouter à perimetres' }), 'France{Enter}')
    await waitFor(() => expect(last.perimetres).toEqual(['France']))
  })

  it('Échap referme le champ sans modifier ; Entrée l’ouvre au clavier', async () => {
    const user = userEvent.setup()
    render(<Sheet />)
    screen.getByRole('button', { name: 'Modifier responsable' }).focus()
    await user.keyboard('{Enter}')
    const field = screen.getByRole('textbox', { name: 'responsable' })
    await user.type(field, 'Alice')
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('textbox', { name: 'responsable' })).toBeNull()
    expect(screen.getByRole('button', { name: 'Modifier responsable' })).toHaveTextContent('—')
    expect(screen.getByRole('button', { name: 'Modifier responsable' })).toHaveFocus()
  })

  it('une valeur hors des bornes : message sous le champ, erreur comptée', async () => {
    const user = userEvent.setup()
    render(<Sheet />)
    // Pas de segment vide pour une propriété obligatoire.
    await user.click(screen.getByRole('button', { name: 'Modifier type_d_application' }))
    expect(within(screen.getByRole('radiogroup')).queryByRole('radio', { name: '—' })).toBeNull()
    await user.keyboard('{Escape}')
    await user.click(screen.getByRole('button', { name: 'Modifier code' }))
    await user.type(screen.getByRole('textbox', { name: 'code' }), 'ABCDE')
    await user.keyboard('{Enter}')
    await waitFor(() => expect(screen.getByLabelText('erreurs')).toHaveTextContent('code'))
    const row = screen.getByRole('button', { name: 'Modifier code' }).closest('.pg-row')
    expect(row).toHaveClass('invalid')
    expect(row).toHaveTextContent('Au plus 3 caractères.')
  })

  it('en lecture seule, aucun champ ne s’ouvre', () => {
    render(<Sheet readOnly />)
    expect(screen.queryByRole('button', { name: /^Modifier / })).toBeNull()
  })
})

// Ticket 61153ea5, comme 223f2395 pour le compagnon : pendant une composition (japonais,
// chinois, coréen), Entrée valide la proposition de caractères, pas le champ.
const COMPOSING = [
  ['composition en cours (Chrome, Edge)', { key: 'Enter', keyCode: 229, isComposing: true }],
  ['validation de composition sous Safari (code 229, isComposing faux)', { key: 'Enter', keyCode: 229 }],
] as const

describe('Entrée pendant une composition (IME) ne valide pas le champ (ticket 61153ea5)', () => {
  it.each(COMPOSING)('pastilles, %s : aucune pastille ajoutée, la saisie reste', async (_name, keyEvent) => {
    const user = userEvent.setup()
    let last: Record<string, unknown> = {}
    render(<Sheet onValues={(v) => (last = v)} />)
    await user.click(screen.getByRole('button', { name: 'Modifier perimetres' }))
    const input = screen.getByRole('textbox', { name: 'Ajouter à perimetres' })
    await user.type(input, 'にほん')
    // L'action par défaut (valider la proposition) n'est pas empêchée.
    expect(fireEvent.keyDown(input, keyEvent)).toBe(true)
    expect(last.perimetres).toBeUndefined()
    expect(screen.getByRole('textbox', { name: 'Ajouter à perimetres' })).toHaveValue('にほん')
    await user.type(input, '{Enter}')
    await waitFor(() => expect(last.perimetres).toEqual(['にほん']))
  })

  it.each(COMPOSING)('champ texte, %s : la ligne reste ouverte', async (_name, keyEvent) => {
    const user = userEvent.setup()
    render(<Sheet />)
    await user.click(screen.getByRole('button', { name: 'Modifier responsable' }))
    const field = screen.getByRole('textbox', { name: 'responsable' })
    await user.type(field, 'やまだ')
    expect(fireEvent.keyDown(field, keyEvent)).toBe(true)
    expect(screen.getByRole('textbox', { name: 'responsable' })).toHaveValue('やまだ')
    await user.keyboard('{Enter}')
    expect(screen.queryByRole('textbox', { name: 'responsable' })).toBeNull()
    expect(screen.getByRole('button', { name: 'Modifier responsable' })).toHaveTextContent('やまだ')
  })

  it('champ texte : Échap pendant une composition l’abandonne sans refermer ni annuler la ligne', async () => {
    const user = userEvent.setup()
    render(<Sheet />)
    await user.click(screen.getByRole('button', { name: 'Modifier responsable' }))
    const field = screen.getByRole('textbox', { name: 'responsable' })
    await user.type(field, 'やまだ')
    expect(fireEvent.keyDown(field, { key: 'Escape', keyCode: 229, isComposing: true })).toBe(true)
    expect(screen.getByRole('textbox', { name: 'responsable' })).toHaveValue('やまだ')
  })
})

// Ticket ae88ff34 (Gael : « quand le champ est prévu multiligne, la sélection l'ouvre dans
// une popup avec le bon composant de lecture pour du markdown »).
describe('champ multiligne dans une fenêtre', () => {
  const LONG = { type: 'object', properties: { note: { type: 'string', format: 'markdown' } } }
  function LongSheet({ readOnly = false, onValues }: { readOnly?: boolean; onValues?: (v: Record<string, unknown>) => void }) {
    const [data, setData] = useState<Record<string, unknown>>({ note: '**gras**' })
    return (
      <PropertySheet
        schema={LONG}
        uischema={sheetUiSchema([{ label: null, names: ['note'] }])}
        data={data}
        saved={{ note: '**gras**' }}
        readOnly={readOnly}
        label="Fiche"
        onChange={(next) => {
          setData(next)
          onValues?.(next)
        }}
      />
    )
  }

  it('se rédige dans la fenêtre ; Annuler ne change rien, Appliquer marque la ligne', async () => {
    const user = userEvent.setup()
    let last: Record<string, unknown> = {}
    render(<LongSheet onValues={(v) => (last = v)} />)
    await user.click(screen.getByRole('button', { name: 'Modifier note' }))
    const dialog = await screen.findByRole('dialog', { name: 'note' })
    const editor = await within(dialog).findByRole('textbox', { name: 'éditeur note' })
    expect(editor).toHaveValue('**gras**')
    await user.click(within(dialog).getByRole('button', { name: 'Annuler' }))
    expect(screen.queryByRole('dialog')).toBeNull()
    await user.click(screen.getByRole('button', { name: 'Modifier note' }))
    const again = await within(await screen.findByRole('dialog', { name: 'note' })).findByRole('textbox', { name: 'éditeur note' })
    await user.clear(again)
    await user.type(again, 'Nouveau texte')
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Appliquer' }))
    await waitFor(() => expect(last.note).toBe('Nouveau texte'))
    expect(screen.getByRole('button', { name: 'Modifier note' }).closest('.pg-row')).toHaveClass('modified')
  })

  it('texte modifié : Échap, la croix et Annuler demandent avant de fermer (ticket C12)', async () => {
    const user = userEvent.setup()
    let last: Record<string, unknown> = {}
    render(<LongSheet onValues={(v) => (last = v)} />)
    await user.click(screen.getByRole('button', { name: 'Modifier note' }))
    const dialog = await screen.findByRole('dialog', { name: 'note' })
    await within(dialog).findByRole('textbox', { name: 'éditeur note' })
    // Rien de changé : Échap ferme tout de suite.
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).toBeNull()

    await user.click(screen.getByRole('button', { name: 'Modifier note' }))
    const again = await within(await screen.findByRole('dialog', { name: 'note' })).findByRole('textbox', { name: 'éditeur note' })
    await user.type(again, ' et plus')
    for (const close of [
      () => user.keyboard('{Escape}'),
      () => user.click(within(screen.getByRole('dialog', { name: 'note' })).getByRole('button', { name: 'Fermer' })),
      () => user.click(within(screen.getByRole('dialog', { name: 'note' })).getByRole('button', { name: 'Annuler' })),
    ]) {
      await close()
      const confirm = await screen.findByRole('dialog', { name: 'Modifications non enregistrées' })
      expect(within(confirm).queryByRole('button', { name: 'Enregistrer et quitter' })).toBeNull()
      await user.click(within(confirm).getByRole('button', { name: 'Rester' }))
      expect(screen.queryByRole('dialog', { name: 'Modifications non enregistrées' })).toBeNull()
      expect(screen.getByRole('textbox', { name: 'éditeur note' })).toHaveValue('**gras** et plus')
    }
    await user.click(within(screen.getByRole('dialog', { name: 'note' })).getByRole('button', { name: 'Annuler' }))
    await user.click(await screen.findByRole('button', { name: 'Quitter sans enregistrer' }))
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(last.note).toBeUndefined()
  })

  it('en lecture seule, la fenêtre ne fait que lire ; Échap la ferme', async () => {
    const user = userEvent.setup()
    render(<LongSheet readOnly />)
    await user.click(screen.getByRole('button', { name: 'Lire note' }))
    const dialog = await screen.findByRole('dialog', { name: 'note' })
    expect(within(dialog).queryByRole('button', { name: 'Appliquer' })).toBeNull()
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).toBeNull()
  })
})

describe('propriété masquée (ticket cfb749d4)', () => {
  it('une propriété marquée x-masquee n’entre dans aucune section', () => {
    const schema = { type: 'object', properties: { a: { type: 'string' }, b: { type: 'string', 'x-masquee': true } } }
    expect(sectionsOf(schema, null, null, 'Sans catégorie').flatMap((s) => s.names)).toEqual(['a'])
  })
})
