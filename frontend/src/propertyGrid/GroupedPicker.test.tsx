import { fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import '../i18n'
import { controlOf } from './controls'
import { GroupedPicker, groupOptions } from './GroupedPicker'

// Sélecteur filtrable rangé par groupes (Gael, 04/12/2026 : filtre en tête, arborescence par
// type d'objet).

const SCHEMA = {
  type: 'string',
  enum: ['app/CRM', 'app/ERP', 'fn/FACTURER', 'inconnu/X'],
  'x-labels': { 'app/CRM': 'CRM', 'app/ERP': 'ERP Élan', 'fn/FACTURER': 'Facturer', 'inconnu/X': 'Référence inconnue' },
  'x-groups': { 'app/CRM': 'Application', 'app/ERP': 'Application', 'fn/FACTURER': 'Fonction applicative' },
}

describe('groupOptions', () => {
  it('groupes triés par libellé, valeur sans groupe en tête ; filtre sans casse ni accents', () => {
    const all = groupOptions(SCHEMA, '')
    expect(all.loose).toEqual(['inconnu/X'])
    expect(all.groups.map((g) => [g.label, g.options])).toEqual([
      ['Application', ['app/CRM', 'app/ERP']],
      ['Fonction applicative', ['fn/FACTURER']],
    ])
    expect(groupOptions(SCHEMA, 'elan').groups.map((g) => g.options)).toEqual([['app/ERP']])
    // Le libellé du groupe compte aussi.
    expect(groupOptions(SCHEMA, 'fonction').groups.map((g) => g.label)).toEqual(['Fonction applicative'])
  })

  it('des choix groupés passent par le sélecteur même s’ils sont peu nombreux', () => {
    expect(controlOf({ type: 'string', enum: ['a', 'b'] })).toBe('segmented')
    expect(controlOf({ type: 'string', enum: ['a', 'b'], 'x-groups': { a: 'G' } })).toBe('select')
  })
})

describe('GroupedPicker', () => {
  function setup(value?: string, required = false) {
    const onChoose = vi.fn()
    render(<GroupedPicker schema={SCHEMA} value={value} label="Objet" required={required} unset="Aucun objet" onChoose={onChoose} />)
    return onChoose
  }

  it('groupes repliés sauf celui de la valeur ; un clic ouvre un groupe et choisit', async () => {
    const onChoose = setup('fn/FACTURER')
    expect(screen.getByRole('button', { name: /^Fonction applicative/ })).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByRole('option', { name: 'Facturer' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.queryByRole('option', { name: 'CRM' })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /^Application/ }))
    await userEvent.click(screen.getByRole('option', { name: 'CRM' }))
    expect(onChoose).toHaveBeenCalledWith('app/CRM')
  })

  it('le filtre ouvre les groupes trouvés ; Entrée choisit le premier ; rien : message', async () => {
    const onChoose = setup()
    const filter = screen.getByLabelText('Filtrer : Objet')
    expect(filter).toHaveFocus()
    await userEvent.type(filter, 'erp{Enter}')
    expect(onChoose).toHaveBeenCalledWith('app/ERP')
    await userEvent.clear(filter)
    await userEvent.type(filter, 'zzz')
    expect(screen.getByText('Aucun choix ne correspond.')).toBeInTheDocument()
  })

  // Ticket f54b76a5, comme 61153ea5 pour la fiche : pendant une composition (japonais,
  // chinois, coréen), Entrée valide la proposition de caractères, pas le premier résultat.
  it.each([
    ['composition en cours (Chrome, Edge)', { key: 'Enter', keyCode: 229, isComposing: true }],
    ['validation de composition sous Safari (code 229, isComposing faux)', { key: 'Enter', keyCode: 229 }],
  ] as const)('Entrée pendant une composition, %s : rien n’est choisi', async (_name, keyEvent) => {
    const onChoose = setup()
    const filter = screen.getByLabelText('Filtrer : Objet')
    await userEvent.type(filter, 'erp')
    // L'action par défaut (valider la proposition) n'est pas empêchée.
    expect(fireEvent.keyDown(filter, keyEvent)).toBe(true)
    expect(onChoose).not.toHaveBeenCalled()
    await userEvent.type(filter, '{Enter}')
    expect(onChoose).toHaveBeenCalledWith('app/ERP')
  })

  it('« Aucun objet » proposé si le champ n’est pas obligatoire', async () => {
    const onChoose = setup('app/CRM')
    await userEvent.click(screen.getByRole('option', { name: 'Aucun objet' }))
    expect(onChoose).toHaveBeenCalledWith(undefined)
  })

  it('obligatoire : pas de « Aucun objet »', () => {
    setup('app/CRM', true)
    expect(screen.queryByRole('option', { name: 'Aucun objet' })).not.toBeInTheDocument()
  })
})
