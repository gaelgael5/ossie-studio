import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import type { CartoDisplay, CartoLinkChoices, CartoObjectReferentielLink } from '../apiClient'
import { ReferentielFields, linkedProperties } from './ReferentielFields'
import type { Props } from './FoldedProperties'

const CHOICES: CartoLinkChoices = {
  slug: 'application',
  links: [
    {
      referentiel: 'pays',
      proprietes: { pays: 'code' },
      properties: ['pays'],
      readable: true,
      truncated: false,
      choices: [
        { value: { pays: 'DE' }, label: 'DE', hint: 'Allemagne' },
        { value: { pays: 'FR' }, label: 'FR', hint: 'France' },
      ],
    },
    {
      referentiel: 'succursales',
      proprietes: { succursale_pays: 'pays', succursale: 'succursale' },
      properties: ['succursale_pays', 'succursale'],
      readable: true,
      truncated: false,
      choices: [{ value: { succursale_pays: 'FR', succursale: 'LILLE' }, label: 'FR+LILLE', hint: '' }],
    },
  ],
}

function setup(values: Props, detailLinks: CartoObjectReferentielLink[] = [], saved: Props = values) {
  const onChange = vi.fn()
  render(
    <MemoryRouter>
      <ReferentielFields choices={CHOICES} values={values} saved={saved} detailLinks={detailLinks} readOnly={false} onChange={onChange} />
    </MemoryRouter>,
  )
  return onChange
}

describe('Fiche d’un objet — valeurs des référentiels (ticket 43478978)', () => {
  it('les propriétés liées sortent de la liste générale', () => {
    expect([...linkedProperties(CHOICES)]).toEqual(['pays', 'succursale_pays', 'succursale'])
  })

  it('choisir une valeur ; une clé composée se remplit d’un coup', async () => {
    const onChange = setup({ nom: 'x' })
    const user = userEvent.setup()
    await user.selectOptions(screen.getByRole('combobox', { name: 'pays' }), 'FR — France')
    expect(onChange).toHaveBeenLastCalledWith({ nom: 'x', pays: 'FR' })
    await user.selectOptions(screen.getByRole('combobox', { name: 'succursale_pays + succursale' }), 'FR+LILLE')
    expect(onChange).toHaveBeenLastCalledWith({ nom: 'x', succursale_pays: 'FR', succursale: 'LILLE' })
  })

  it('valeur enregistrée présente : état et lien vers le référentiel', () => {
    setup({ pays: 'FR' }, [{ referentiel: 'pays', title: 'Pays', properties: ['pays'], value: 'FR', parts: ['FR'], status: 'found' }])
    expect(screen.getByRole('combobox', { name: 'pays' })).toHaveDisplayValue('FR — France')
    expect(screen.getByText('présente dans le référentiel')).toBeInTheDocument()
    expect(screen.getAllByRole('link', { name: 'Voir dans le référentiel' })[0]).toHaveAttribute('href', '/referentiels/pays?valeur=FR')
  })

  it('valeur absente : gardée telle quelle et signalée', () => {
    setup({ pays: 'IT' }, [{ referentiel: 'pays', title: 'Pays', properties: ['pays'], value: 'IT', parts: ['IT'], status: 'absent' }])
    expect(screen.getByRole('combobox', { name: 'pays' })).toHaveDisplayValue('IT (absente du référentiel)')
    expect(screen.getByText('absente du référentiel : choisissez une valeur du référentiel')).toBeInTheDocument()
  })
})

describe('Fiche d’un objet — affichage par valeur (ticket 65cacaec)', () => {
  const DISPLAY: CartoDisplay = {
    slug: 'application',
    rules: [
      { property: 'pays', value: 'FR', icon: 'valide', color: '#2e7d32' },
      { property: 'pays', value: 'DE', icon: 'disparue', color: '#c62828' },
    ],
    icons: [{ code: 'valide', label: 'Validé', svg: 'M5 12l5 5 9-10' }],
    properties: [],
  }
  function show(values: Props, display: CartoDisplay = DISPLAY) {
    render(
      <MemoryRouter>
        <ReferentielFields choices={CHOICES} values={values} saved={values} detailLinks={[]} readOnly onChange={vi.fn()} display={display} />
      </MemoryRouter>,
    )
  }

  it('l’icône réglée, dans sa couleur, devant la valeur', () => {
    show({ pays: 'FR' })
    const icon = screen.getByRole('img', { name: 'Validé' })
    expect(icon).toHaveAttribute('fill', '#2e7d32')
    expect(icon.querySelector('path')).toHaveAttribute('d', 'M5 12l5 5 9-10')
    expect(screen.getByTestId('carto-value-icon-pays')).toHaveTextContent('FR')
    // Pas de doublon (Gael : « L'affichage est double ») : en lecture, plus de liste.
    expect(screen.queryByRole('combobox', { name: 'pays' })).toBeNull()
  })

  it('en édition, l’icône devant la liste, la valeur n’est pas répétée', () => {
    render(
      <MemoryRouter>
        <ReferentielFields choices={CHOICES} values={{ pays: 'FR' }} saved={{ pays: 'FR' }} detailLinks={[]} readOnly={false} onChange={vi.fn()} display={DISPLAY} />
      </MemoryRouter>,
    )
    expect(screen.getByRole('combobox', { name: 'pays' })).toHaveDisplayValue('FR — France')
    expect(screen.getByTestId('carto-value-icon-pays')).not.toHaveTextContent('FR')
    expect(screen.getByRole('img', { name: 'Validé' })).toBeInTheDocument()
  })

  it('sans règle, icône disparue ou référentiel d’icônes absent : la valeur s’affiche comme avant', () => {
    show({ pays: 'DE' })
    expect(screen.queryByRole('img')).toBeNull()
    screen.getByRole('combobox', { name: 'pays' })
  })

  it('référentiel d’icônes supprimé : aucune icône, aucune erreur', () => {
    show({ pays: 'FR' }, { ...DISPLAY, icons: null })
    expect(screen.queryByRole('img')).toBeNull()
  })
})
