import { render, screen } from '@testing-library/react'
import { expect, test } from 'vitest'
import i18n from '../i18n'
import { ValidationBadge } from './ValidationBadge'

// Signalétique commune aux propositions de skills et de MCP (epic « Compagnons — lot 2 »).

test('une proposition en attente porte la vignette « En attente de validation »', async () => {
  await i18n.changeLanguage('fr')
  render(<ValidationBadge status="pending" />)
  expect(screen.getByText('En attente de validation')).toHaveClass('badge', 'badge-warn')
})

test('une proposition refusée le dit', async () => {
  await i18n.changeLanguage('fr')
  render(<ValidationBadge status="refused" />)
  expect(screen.getByText('Validation refusée')).toHaveClass('badge', 'badge-danger')
})

test('une proposition validée ne porte aucune vignette', () => {
  const { container } = render(<ValidationBadge status="validated" />)
  expect(container).toBeEmptyDOMElement()
})

test('la vignette est traduite en anglais', async () => {
  await i18n.changeLanguage('en')
  render(<ValidationBadge status="pending" />)
  expect(screen.getByText('Awaiting validation')).toBeInTheDocument()
  await i18n.changeLanguage('fr')
})
