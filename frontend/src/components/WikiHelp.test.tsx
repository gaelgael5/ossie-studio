import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import '../i18n'
import { WikiHelp } from './WikiHelp'

// Ticket 41045248 : le bouton « Aide » ouvre le cours du wiki dans un nouvel onglet.

describe('Bouton Aide vers le wiki', () => {
  it.each([
    ['archimate', 'ArchiMate-en-acc%C3%A9l%C3%A9r%C3%A9'],
    ['bpmn', 'BPMN-en-acc%C3%A9l%C3%A9r%C3%A9'],
    ['dmn', 'DMN-en-acc%C3%A9l%C3%A9r%C3%A9'],
    // Ticket 2557e78c : la liste des référentiels, puis la fiche d'un référentiel.
    ['referentiels', 'R%C3%A9f%C3%A9rentiels'],
    ['referentiel', 'Fiche-r%C3%A9f%C3%A9rentiel'],
    // Bloc Métriques d'un domaine (Gael, 06/12/2026).
    ['domainMetrics', 'Domaine-M%C3%A9triques'],
  ] as const)('%s : la page du wiki, dans un nouvel onglet', (topic, page) => {
    render(<WikiHelp topic={topic} />)
    const link = screen.getByRole('link', { name: 'Aide' })
    expect(link).toHaveAttribute('href', `https://github.com/gaelgael5/ossie-studio/wiki/${page}`)
    expect(link).toHaveAttribute('target', '_blank')
    expect(link).toHaveAttribute('rel', 'noopener noreferrer')
  })
})
