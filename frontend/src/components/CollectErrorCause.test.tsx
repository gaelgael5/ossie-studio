import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import '../i18n'
import { CollectErrorCause, splitScanMessage } from './CollectErrorCause'

describe('CollectErrorCause', () => {
  it('dit la cause, le détail et quoi faire', () => {
    render(<CollectErrorCause cause="too_large" detail="612 KB > 512 KB (taille_max_ko)" />)
    expect(screen.getByText('Document trop volumineux : il n’a pas été copié.')).toBeInTheDocument()
    expect(screen.getByText('612 KB > 512 KB (taille_max_ko)')).toBeInTheDocument()
    expect(screen.getByText(/Taille maximale d’un document/)).toBeInTheDocument()
  })

  it('traduit une cause avec « : » (règle des conventions)', () => {
    render(<CollectErrorCause cause="convention:unknown_key" detail="foo" />)
    expect(screen.getByText('Schéma produit avec une clé non standard.')).toBeInTheDocument()
  })

  // Ticket d9de1dd8 : une exception inattendue d'un parseur est dite comme un défaut du
  // parseur, avec quoi faire — pas par le repli « Erreur « code » ».
  it('dit le défaut d’un parseur sur un fichier', () => {
    render(<CollectErrorCause cause="parser_crashed" detail="AttributeError: 'str' object has no attribute 'get'" />)
    expect(screen.getByText('Le parseur a rencontré une erreur inattendue en lisant ce fichier.')).toBeInTheDocument()
    expect(screen.getByText("AttributeError: 'str' object has no attribute 'get'")).toBeInTheDocument()
    expect(screen.getByText(/Défaut du parseur .* signalez-le avec le nom du fichier/)).toBeInTheDocument()
  })

  it('dit l’arrêt d’un parseur entier', () => {
    render(<CollectErrorCause cause="plugin_crashed" detail="graphql: RecursionError: maximum recursion depth" />)
    expect(screen.getByText(/Le parseur s’est arrêté sur une erreur inattendue/)).toBeInTheDocument()
    expect(screen.getByText(/Les autres parseurs de la source ont été collectés/)).toBeInTheDocument()
  })

  // Ticket 80ff1256 : une étape qui suit les parseurs (modules, résolution, liens) arrêtée
  // par une exception inattendue est dite comme un défaut, avec quoi faire.
  it('dit l’arrêt d’une étape de la collecte', () => {
    render(<CollectErrorCause cause="step_crashed" detail="RuntimeError: panne simulée" />)
    expect(screen.getByText(/Une étape de la collecte .* s’est arrêtée sur une erreur inattendue/)).toBeInTheDocument()
    expect(screen.getByText(/Les parseurs ont été collectés/)).toBeInTheDocument()
  })

  it('cause inconnue : le code, jamais une clé i18n brute', () => {
    render(<CollectErrorCause cause="nouvelle_cause" />)
    expect(screen.getByText('Erreur « nouvelle_cause ».')).toBeInTheDocument()
  })

  it('sépare code et détail d’un message de scan', () => {
    expect(splitScanMessage('syntax\nline 3: oops')).toEqual({ cause: 'syntax', detail: 'line 3: oops' })
    expect(splitScanMessage('syntax')).toEqual({ cause: 'syntax', detail: '' })
  })
})
