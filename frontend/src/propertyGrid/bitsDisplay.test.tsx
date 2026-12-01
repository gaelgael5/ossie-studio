import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import '../i18n'
import { decodeBits, withBit } from './display'
import { BitsDisplayDialog } from './DisplaySettingsDialog'
import { PropertySheet } from './PropertySheet'
import { sheetUiSchema } from './uischema'
import { GridValue } from './valueKinds'
import type { PropertySettings } from './valueKinds'

// Ticket 29918d9c : un entier en masque de bits, un badge par bit allumé.

const INT = { type: 'integer' }
const BITS = [
  { bit: 0, libelle: 'Lecture', couleur: '#1565c0' },
  { bit: 1, libelle: 'Écriture', couleur: '#2e7d32' },
  { bit: 2, libelle: 'Admin', couleur: '#c62828' },
]
const DROITS: PropertySettings = { affichage: { mode: 'bits', rendu: 'badge', bits: BITS } }

function labels(container: Element): string[] {
  return Array.from(container.querySelectorAll('.pv-badge')).map((b) => b.querySelector('.pv-badge-label')?.textContent ?? b.textContent ?? '')
}

describe('Masque de bits (ticket 29918d9c)', () => {
  it('décodage et recalcul : les bits non déclarés sont conservés', () => {
    expect(decodeBits(5, BITS).on.map((b) => b.libelle)).toEqual(['Lecture', 'Admin'])
    expect(decodeBits(13, BITS).unknown).toBe(1)
    expect(withBit(5, 1, true)).toBe(7)
    expect(withBit(13, 2, false)).toBe(9)
    expect(withBit(2 ** 31, 31, false)).toBe(0)
  })

  it('critères 1 et 3 : un badge par bit allumé et déclaré, puis « +1 bit inconnu » (valeur brute en infobulle)', () => {
    const five = render(<GridValue schema={INT} value={5} settings={DROITS} />)
    expect(labels(five.container)).toEqual(['Lecture', 'Admin'])
    five.unmount()
    const thirteen = render(<GridValue schema={INT} value={13} settings={DROITS} />)
    expect(labels(thirteen.container)).toEqual(['Lecture', 'Admin', '+1 bit inconnu'])
    expect(screen.getByText('+1 bit inconnu')).toHaveAttribute('title', 'Valeur brute : 13')
    thirteen.unmount()
    const zero = render(<GridValue schema={INT} value={0} settings={DROITS} />)
    expect(zero.container.textContent).toBe('—')
    zero.unmount()
    render(<GridValue schema={INT} value={-3} settings={DROITS} />)
    expect(screen.getByRole('img', { name: 'Valeur qui n’est pas un masque de bits (entier positif)' })).toBeInTheDocument()
  })

  it('critères 2 et 3 : cocher « Écriture » donne 7 ; décocher « Admin » sur 13 donne 9', async () => {
    const onChange = vi.fn()
    function Sheet({ initial }: { initial: number }) {
      const [data, setData] = useState<Record<string, unknown>>({ droits: initial })
      return (
        <PropertySheet
          schema={{ type: 'object', properties: { droits: INT } }}
          uischema={sheetUiSchema([{ label: null, names: ['droits'] }])}
          data={data}
          saved={{ droits: initial }}
          readOnly={false}
          label="Fiche"
          settings={{ droits: DROITS }}
          onChange={(next) => {
            setData(next)
            onChange(next)
          }}
        />
      )
    }
    const first = render(<Sheet initial={5} />)
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Modifier droits' }))
    const group = screen.getByRole('group', { name: 'droits' })
    await user.click(within(group).getAllByRole('checkbox')[1])
    expect(onChange).toHaveBeenLastCalledWith({ droits: 7 })
    first.unmount()
    render(<Sheet initial={13} />)
    await user.click(screen.getByRole('button', { name: 'Modifier droits' }))
    await user.click(within(screen.getByRole('group', { name: 'droits' })).getAllByRole('checkbox')[2])
    expect(onChange).toHaveBeenLastCalledWith({ droits: 9 })
  })

  it('critère 4 : la fenêtre refuse le bit 32, un bit en double et un libellé vide ; puis applique dans l’ordre réglé', async () => {
    const onApply = vi.fn()
    render(
      <BitsDisplayDialog
        title="Affichage de « droits »"
        display={undefined}
        source={{ icons: [], canCreateIcons: false }}
        readOnly={false}
        onApply={onApply}
        onClose={() => undefined}
      />,
    )
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: '+ Ajouter un bit' }))
    await user.click(screen.getByRole('button', { name: '+ Ajouter un bit' }))
    expect(screen.getByRole('spinbutton', { name: 'Bit de la ligne 2' })).toHaveValue(1)
    expect(screen.getAllByText('Le libellé est obligatoire.')).toHaveLength(2)
    expect(screen.getByRole('button', { name: 'Appliquer' })).toBeDisabled()
    await user.type(screen.getByRole('textbox', { name: 'Libellé de la ligne 1' }), 'Lecture')
    await user.type(screen.getByRole('textbox', { name: 'Libellé de la ligne 2' }), 'Admin')
    const bit2 = screen.getByRole('spinbutton', { name: 'Bit de la ligne 2' })
    await user.clear(bit2)
    await user.type(bit2, '32')
    expect(screen.getByText('Un bit de 0 à 31.')).toBeInTheDocument()
    await user.clear(bit2)
    await user.type(bit2, '0')
    expect(screen.getAllByText('Le bit 0 est déjà déclaré.')).toHaveLength(2)
    await user.clear(bit2)
    await user.type(bit2, '2')
    expect(screen.getByText('= 4')).toBeInTheDocument()
    // L'ordre d'affichage : « Admin » d'abord.
    await user.click(screen.getByRole('button', { name: 'Monter la ligne 2' }))
    await user.click(screen.getByRole('button', { name: 'Appliquer' }))
    expect(onApply).toHaveBeenCalledWith({
      mode: 'bits',
      rendu: 'badge',
      bits: [
        { bit: 2, libelle: 'Admin', couleur: '#2563eb' },
        { bit: 0, libelle: 'Lecture', couleur: '#2563eb' },
      ],
    })
  })
})
