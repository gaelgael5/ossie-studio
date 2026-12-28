import { act, renderHook } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { conflictingFields, mergedValues, noEdits, sameFormValue, settledEdits, useFieldEdit, useFormEdits, withEdit } from './formEdits'

// Cause commune n° 4 (ticket 83b95514) : l'utilitaire seul. Les écrans qui s'en servent ont
// leurs propres tests de reproduction (C7, C10, C11).

interface Book {
  title: string
  summary: string
  tags: string[]
}

const read: Book = { title: 'Les Sables', summary: 'Un désert.', tags: ['sf'] }

describe('formEdits — fonctions pures', () => {
  it('une modification survit à une relecture, un champ non modifié la suit', () => {
    const state = withEdit(read, noEdits<Book>(), 'title', 'Les Sables (poche)')
    const reread: Book = { title: 'Les Sables', summary: 'Un désert, des vers.', tags: ['sf', 'classique'] }
    expect(mergedValues(reread, state)).toEqual({ title: 'Les Sables (poche)', summary: 'Un désert, des vers.', tags: ['sf', 'classique'] })
    expect(conflictingFields(reread, state)).toEqual([])
  })

  it('revenir à la valeur lue retire la modification', () => {
    const state = withEdit(read, withEdit(read, noEdits<Book>(), 'tags', ['sf', 'x']), 'tags', ['sf'])
    expect(state.edits).toEqual({})
  })

  it('le serveur change un champ que la personne a aussi modifié : sa saisie reste, le conflit est signalé', () => {
    const state = withEdit(read, noEdits<Book>(), 'summary', 'Ma version.')
    const reread = { ...read, summary: 'Version écrite ailleurs.' }
    expect(mergedValues(reread, state).summary).toBe('Ma version.')
    expect(conflictingFields(reread, state)).toEqual(['summary'])
  })

  it('après l’envoi, seules les modifications envoyées telles quelles sont retirées', () => {
    const sentState = withEdit(read, withEdit(read, noEdits<Book>(), 'title', 'A'), 'summary', 'B')
    const sent = sentState.edits
    // Pendant l'envoi, la personne retape le résumé.
    const typed = withEdit(read, sentState, 'summary', 'B, puis C')
    const after = settledEdits(typed, sent)
    expect(after.edits).toEqual({ summary: 'B, puis C' })
    // La relecture rend ce qui a été envoyé : pas de conflit pour la frappe gardée.
    expect(conflictingFields({ title: 'A', summary: 'B', tags: ['sf'] }, after)).toEqual([])
  })

  it('compare listes et objets par leur contenu', () => {
    expect(sameFormValue({ a: 1, b: [1, 2] }, { b: [1, 2], a: 1 })).toBe(true)
    expect(sameFormValue({ a: 1 }, { a: 1, b: undefined })).toBe(true)
    expect(sameFormValue([1, 2], [2, 1])).toBe(false)
    expect(sameFormValue(null, {})).toBe(false)
  })
})

describe('formEdits — useFormEdits', () => {
  it('suit la relecture, garde la saisie, et « Annuler » vide les modifications', () => {
    const { result, rerender } = renderHook(({ server }) => useFormEdits(server), { initialProps: { server: read } })
    expect(result.current.dirty).toBe(false)
    act(() => result.current.set('title', 'Les Sables (poche)'))
    expect(result.current.dirty).toBe(true)
    rerender({ server: { ...read, summary: 'Relu.' } })
    expect(result.current.values).toEqual({ title: 'Les Sables (poche)', summary: 'Relu.', tags: ['sf'] })
    act(() => result.current.discard())
    expect(result.current.dirty).toBe(false)
    expect(result.current.values.title).toBe('Les Sables')
  })

  it('une frappe faite pendant un enregistrement est conservée', () => {
    const { result, rerender } = renderHook(({ server }) => useFormEdits(server), { initialProps: { server: read } })
    act(() => result.current.set('summary', 'Envoyé'))
    const sent = result.current.sending()
    act(() => result.current.set('summary', (v) => `${v} et retapé`))
    // Le serveur a enregistré ce qui est parti ; l'écran l'a relu.
    rerender({ server: { ...read, summary: 'Envoyé' } })
    act(() => result.current.settle(sent))
    expect(result.current.values.summary).toBe('Envoyé et retapé')
    expect(result.current.dirty).toBe(true)
    expect(result.current.changedElsewhere).toEqual([])
  })

  it('un enregistrement sans frappe pendant l’envoi laisse le formulaire propre', () => {
    const { result, rerender } = renderHook(({ server }) => useFormEdits(server), { initialProps: { server: read } })
    act(() => result.current.set('tags', (tags) => [...tags, 'classique']))
    const sent = result.current.sending()
    rerender({ server: { ...read, tags: ['sf', 'classique'] } })
    act(() => result.current.settle(sent))
    expect(result.current.dirty).toBe(false)
    expect(result.current.values.tags).toEqual(['sf', 'classique'])
  })

  it('`base` reste la valeur de départ d’un champ modifié, et suit la lecture sinon', () => {
    const { result, rerender } = renderHook(({ server }) => useFormEdits(server), { initialProps: { server: read } })
    act(() => result.current.set('summary', 'Saisie'))
    rerender({ server: { ...read, title: 'Les Sables II', summary: 'Ailleurs' } })
    expect(result.current.base('summary')).toBe('Un désert.')
    expect(result.current.base('title')).toBe('Les Sables II')
    expect(result.current.changedElsewhere).toEqual(['summary'])
  })
})

describe('useFieldEdit : un formulaire d’un seul champ (cause C, ticket 133374a1)', () => {
  it('suit la relecture tant qu’on n’y touche pas, garde une saisie, la retire une fois envoyée', () => {
    const { result, rerender } = renderHook(({ server }) => useFieldEdit(server), { initialProps: { server: 'Ventes' } })
    rerender({ server: 'Logistique' })
    expect(result.current.value).toBe('Logistique')
    expect(result.current.dirty).toBe(false)
    expect(result.current.sending()).toEqual({ value: 'Logistique' })

    act(() => result.current.set('Achats'))
    rerender({ server: 'Ventes' })
    expect(result.current.value).toBe('Achats')
    expect(result.current.dirty).toBe(true)

    const sent = result.current.sending()
    rerender({ server: 'Achats' })
    act(() => result.current.settle(sent))
    expect(result.current.dirty).toBe(false)
    expect(result.current.value).toBe('Achats')

    act(() => result.current.set('Ventes'))
    act(() => result.current.discard())
    expect(result.current.value).toBe('Achats')
  })
})
