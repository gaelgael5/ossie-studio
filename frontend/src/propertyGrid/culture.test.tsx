import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import { PropertySheet } from './PropertySheet'
import { sheetUiSchema } from './uischema'
import { CompactValue, GridValue } from './valueKinds'

// Ticket 27392178 : les grilles (et les listes) montrent nombres et dates selon la culture.

const plain = (text: string | null) => (text ?? '').replace(/[\u00a0\u202f]/g, ' ')

afterEach(async () => {
  localStorage.clear()
  await i18n.changeLanguage('fr')
})

describe('Grilles selon la culture (ticket 27392178)', () => {
  it('critères 1 et 2 : fr-FR puis en-US, en grille et en liste', async () => {
    await i18n.changeLanguage('fr-FR')
    const fr = render(
      <>
        <GridValue schema={{ type: 'number' }} value={3500.5} />
        <span>|</span>
        <CompactValue schema={{ type: 'string', format: 'date' }} value="2026-08-14" />
      </>,
    )
    expect(plain(fr.container.textContent)).toBe('3 500,5|14/08/2026')
    fr.unmount()
    await i18n.changeLanguage('en-US')
    const en = render(
      <>
        <GridValue schema={{ type: 'number' }} value={3500.5} />
        <span>|</span>
        <GridValue schema={{ type: 'string', format: 'date' }} value="2026-08-14" />
      </>,
    )
    expect(en.container.textContent).toBe('3,500.5|8/14/2026')
  })

  it('critère 6 : date mal formée, la valeur brute avec un avertissement', async () => {
    await i18n.changeLanguage('fr-FR')
    render(<GridValue schema={{ type: 'string', format: 'date' }} value="2026-13-45" />)
    expect(screen.getByRole('img', { name: 'Date illisible : la valeur est montrée telle quelle.' })).toBeInTheDocument()
    expect(document.body).toHaveTextContent('2026-13-45')
  })

  it('critère 5 : saisir « 1 250,75 » en fr-FR enregistre 1250.75', async () => {
    await i18n.changeLanguage('fr-FR')
    const onChange = vi.fn()
    function Sheet() {
      const [data, setData] = useState<Record<string, unknown>>({ cout: 3500.5 })
      return (
        <PropertySheet
          schema={{ type: 'object', properties: { cout: { type: 'number' } } }}
          uischema={sheetUiSchema([{ label: null, names: ['cout'] }])}
          data={data}
          saved={{ cout: 3500.5 }}
          readOnly={false}
          label="Fiche"
          onChange={(next) => {
            setData(next)
            onChange(next)
          }}
        />
      )
    }
    render(<Sheet />)
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Modifier cout' }))
    const input = screen.getByRole('textbox', { name: 'cout' })
    expect(plain((input as HTMLInputElement).value)).toBe('3 500,5')
    await user.clear(input)
    await user.type(input, '1 250,75')
    expect(onChange).toHaveBeenLastCalledWith({ cout: 1250.75 })
  })
})
