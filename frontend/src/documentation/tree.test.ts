import { describe, expect, it } from 'vitest'
import type { DocumentationDirectory, DocumentationDocument, DocumentationNature } from '../apiClient'
import {
  ancestorsOf,
  buildTree,
  directoryChoices,
  directoryContent,
  findDirectoryNode,
  matchesFilters,
  nearestDirectory,
  parentOf,
  visibleNodes,
} from './tree'
import { readView, writeView } from './view'

// Arborescence de l'espace Documentation (ticket ecd59686) : rangement, tri, filtres.

function dir(id: string, title = ''): DocumentationDirectory {
  const cut = id.lastIndexOf('/')
  return { id, parent: cut < 0 ? '' : id.slice(0, cut), slug: id.slice(cut + 1), title, state: null }
}

function doc(id: string, nature: DocumentationNature, title: string, url?: string): DocumentationDocument {
  const cut = id.lastIndexOf('/')
  return {
    id,
    directory: cut < 0 ? '' : id.slice(0, cut),
    slug: id.slice(cut + 1),
    nature,
    title,
    path: `documentation/${id}.md`,
    files: [`documentation/${id}.md`],
    readonly: nature === 'raw_copy',
    problems: [],
    state: null,
    ...(url ? { url } : {}),
  }
}

const DIRECTORIES = [dir('architecture', 'Architecture'), dir('architecture/guides', 'Guides'), dir('vide', 'Vide')]
const DOCUMENTS = [
  doc('bienvenue', 'local', 'Bienvenue'),
  doc('architecture/principes', 'local', 'Principes'),
  doc('architecture/guides/crm', 'raw_copy', 'Guide du CRM'),
  doc('architecture/guides/wiki', 'link', 'Wiki', 'https://wiki.example.org/accueil'),
]

function shape(nodes: ReturnType<typeof buildTree>): unknown[] {
  return nodes.map((n) => (n.kind === 'directory' ? [n.title, n.count, shape(n.children)] : n.title))
}

describe('arborescence de la Documentation', () => {
  it('range les documents dans leurs répertoires, répertoires d’abord, par nom affiché', () => {
    expect(shape(buildTree(DIRECTORIES, DOCUMENTS))).toEqual([
      ['Architecture', 3, [['Guides', 2, ['Guide du CRM', 'Wiki']], 'Principes']],
      ['Vide', 0, []],
      'Bienvenue',
    ])
  })

  it('un filtre ne garde que les documents retenus et leurs répertoires', () => {
    expect(shape(buildTree(DIRECTORIES, DOCUMENTS, { natures: ['raw_copy'], text: '' }))).toEqual([
      ['Architecture', 1, [['Guides', 1, ['Guide du CRM']]]],
    ])
    // Le texte : titre, emplacement ou adresse, sans casse ni accents.
    expect(shape(buildTree(DIRECTORIES, DOCUMENTS, { natures: [], text: 'PRINCIPES' }))).toEqual([['Architecture', 1, ['Principes']]])
    expect(shape(buildTree(DIRECTORIES, DOCUMENTS, { natures: [], text: 'wiki.example' }))).toEqual([
      ['Architecture', 1, [['Guides', 1, ['Wiki']]]],
    ])
    expect(buildTree(DIRECTORIES, DOCUMENTS, { natures: ['link'], text: 'crm' })).toEqual([])
  })

  it('le texte cherché ignore la casse et les accents', () => {
    const document = doc('referentiel', 'local', 'Référentiel des données')
    expect(matchesFilters(document, { natures: [], text: 'referentiel' })).toBe(true)
    expect(matchesFilters(document, { natures: [], text: 'DONNÉES' })).toBe(true)
    expect(matchesFilters(document, { natures: ['link'], text: '' })).toBe(false)
  })

  it('un répertoire que la liste ne nomme pas se déduit de ses documents', () => {
    expect(shape(buildTree([], [doc('a/b/note', 'local', 'Note')]))).toEqual([['a', 1, [['b', 1, ['Note']]]]])
  })

  it('les nœuds visibles suivent les répertoires repliés', () => {
    const nodes = buildTree(DIRECTORIES, DOCUMENTS)
    expect(visibleNodes(nodes, new Set()).map((n) => n.id)).toEqual([
      'architecture',
      'architecture/guides',
      'architecture/guides/crm',
      'architecture/guides/wiki',
      'architecture/principes',
      'vide',
      'bienvenue',
    ])
    expect(visibleNodes(nodes, new Set(['architecture'])).map((n) => n.id)).toEqual(['architecture', 'vide', 'bienvenue'])
  })

  it('parents, répertoire le plus proche, nœud d’un répertoire', () => {
    expect(parentOf('a/b/c')).toBe('a/b')
    expect(parentOf('a')).toBe('')
    expect(ancestorsOf('a/b/c')).toEqual(['a', 'a/b'])
    expect(nearestDirectory('architecture/guides/disparu', DIRECTORIES)).toBe('architecture/guides')
    expect(nearestDirectory('inconnu/ailleurs', DIRECTORIES)).toBe('')
    const nodes = buildTree(DIRECTORIES, DOCUMENTS)
    expect(findDirectoryNode(nodes, 'architecture/guides')?.title).toBe('Guides')
    expect(findDirectoryNode(nodes, 'absent')).toBeNull()
  })

  it('les répertoires proposés : la racine puis les chemins lisibles ; le contenu d’un répertoire', () => {
    expect(directoryChoices(DIRECTORIES).map((c) => c.label)).toEqual(['', 'Architecture', 'Architecture › Guides', 'Vide'])
    expect(directoryContent('architecture', DIRECTORIES, DOCUMENTS)).toEqual({ documents: 3, directories: 1 })
    expect(directoryContent('vide', DIRECTORIES, DOCUMENTS)).toEqual({ documents: 0, directories: 0 })
  })
})

describe('vue de la Documentation dans l’URL', () => {
  it('lit la sélection, les filtres et les répertoires repliés', () => {
    const view = readView(new URLSearchParams('doc=architecture/guide&q=crm&nature=link,raw_copy,autre&replie=vide,architecture'))
    expect(view).toEqual({
      doc: 'architecture/guide',
      dir: '',
      text: 'crm',
      natures: ['raw_copy', 'link'],
      closed: ['vide', 'architecture'],
    })
  })

  it('écrit la vue sans toucher aux autres paramètres ; un document ouvert efface le répertoire', () => {
    const next = writeView(new URLSearchParams('autre=1&dir=vide'), {
      doc: 'a/b',
      dir: 'vide',
      text: '',
      natures: ['local'],
      closed: ['z', 'a'],
    })
    expect(next.toString()).toBe('autre=1&doc=a%2Fb&nature=local&replie=a%2Cz')
    expect(readView(next)).toEqual({ doc: 'a/b', dir: '', text: '', natures: ['local'], closed: ['a', 'z'] })
  })
})
