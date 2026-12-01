import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import '../i18n'
import { PropertySheet } from './PropertySheet'
import { sheetUiSchema } from './uischema'
import { CompactValue, GridValue } from './valueKinds'
import type { PropertySettings } from './valueKinds'

// Ticket 39c5e8f0 : contrôle « E-mail », une adresse cliquable en mailto.

const TEXT = { type: 'string' }
const EMAIL: PropertySettings = { controle: { type: 'email' } }

describe('E-mail en mailto (ticket 39c5e8f0)', () => {
  it('critère 1 : l’adresse cliquable en mailto (encodée)', () => {
    render(<GridValue schema={TEXT} value="equipe@exemple.org" settings={EMAIL} />)
    expect(screen.getByRole('link', { name: 'equipe@exemple.org' })).toHaveAttribute('href', 'mailto:equipe@exemple.org')
  })

  it('critère 2 : deux adresses séparées par « ; » ou « , » : deux liens, aussi en liste', () => {
    const grid = render(<GridValue schema={TEXT} value="a@x.org; b@y.org" settings={EMAIL} />)
    expect(screen.getAllByRole('link').map((a) => a.getAttribute('href'))).toEqual(['mailto:a@x.org', 'mailto:b@y.org'])
    grid.unmount()
    render(<CompactValue schema={TEXT} value="a@x.org, b+tag@y.org" settings={EMAIL} />)
    expect(screen.getAllByRole('link').map((a) => a.getAttribute('href'))).toEqual(['mailto:a@x.org', 'mailto:b%2Btag@y.org'])
  })

  it('critère 3 : « pas une adresse », texte non cliquable avec avertissement', () => {
    render(<GridValue schema={TEXT} value="pas une adresse" settings={EMAIL} />)
    expect(screen.queryByRole('link')).toBeNull()
    expect(screen.getByRole('img', { name: 'Pas une adresse e-mail : non cliquable.' })).toBeInTheDocument()
  })

  it('critère 4 : `format: email` sans réglage, même rendu', () => {
    render(<GridValue schema={{ type: 'string', format: 'email' }} value="equipe@exemple.org" />)
    expect(screen.getByRole('link', { name: 'equipe@exemple.org' })).toHaveAttribute('href', 'mailto:equipe@exemple.org')
  })

  it('édition : champ texte, une adresse mal formée signalée sans bloquer', async () => {
    const onChange = vi.fn()
    function Sheet() {
      const [data, setData] = useState<Record<string, unknown>>({ contact: 'equipe@exemple.org' })
      return (
        <PropertySheet
          schema={{ type: 'object', properties: { contact: TEXT } }}
          uischema={sheetUiSchema([{ label: null, names: ['contact'] }])}
          data={data}
          saved={{ contact: 'equipe@exemple.org' }}
          readOnly={false}
          label="Fiche"
          settings={{ contact: EMAIL }}
          onChange={(next) => {
            setData(next)
            onChange(next)
          }}
        />
      )
    }
    render(<Sheet />)
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Modifier contact' }))
    const input = screen.getByRole('textbox', { name: 'contact' })
    await user.type(input, '; equipe')
    expect(screen.getByText('Une adresse n’a pas la forme nom@domaine : elle ne sera pas cliquable.')).toBeInTheDocument()
    expect(onChange).toHaveBeenLastCalledWith({ contact: 'equipe@exemple.org; equipe' })
  })
})
