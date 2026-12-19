import { describe, expect, it } from 'vitest'
import {
  NO_PAGINATION,
  checkPagination,
  firstPageRequest,
  paginationDocument,
  paginationDraftOf,
  samePagination,
  withMode,
} from './apiPagination'
import type { PaginationDraft } from './apiPagination'
import type { RestRequest } from './restRequest'

// Réglage de pagination d'un import par API (ticket 1d19915c) : l'écran le vérifie comme le
// serveur (`parse_pagination`), l'écrit comme lui (`pagination_document`) et montre le
// curl de la première page (`first_request`).

function draft(over: Partial<PaginationDraft> = {}): PaginationDraft {
  return { ...NO_PAGINATION, ...over }
}

const REQUEST: RestRequest = {
  method: 'GET',
  path: '/v1/pays',
  query: [['limit', '20']],
  headers: [],
  body: undefined,
  timeout_ms: 30000,
}

describe('checkPagination : comme le serveur', () => {
  it('« Aucune » est toujours bonne ; un mode d’un autre format est refusé', () => {
    expect(checkPagination(NO_PAGINATION, 'rest')).toEqual([])
    expect(checkPagination(NO_PAGINATION, 'graphql')).toEqual([])
    expect(checkPagination(draft({ mode: 'relay', pageInfo: 'pays.pageInfo', items: 'pays.nodes' }), 'rest')).toEqual(['mode'])
    expect(checkPagination(draft({ mode: 'page', param: 'page' }), 'graphql')).toEqual(['mode'])
  })

  it('numéro de page : paramètre requis, première page 0 ou 1, taille et son paramètre ensemble', () => {
    expect(checkPagination(withMode(NO_PAGINATION, 'page'), 'rest')).toEqual([])
    expect(checkPagination(draft({ mode: 'page', param: ' ' }), 'rest')).toEqual(['param'])
    expect(checkPagination(draft({ mode: 'page', param: 'page', first: '2' }), 'rest')).toEqual(['first'])
    expect(checkPagination(draft({ mode: 'page', param: 'page', size: '50' }), 'rest')).toEqual(['size_param'])
    expect(checkPagination(draft({ mode: 'page', param: 'page', sizeParam: 'per_page' }), 'rest')).toEqual(['size'])
    expect(checkPagination(draft({ mode: 'page', param: 'page', sizeParam: 'per_page', size: '0' }), 'rest')).toEqual(['size'])
    expect(checkPagination(draft({ mode: 'page', param: 'page', sizeParam: 'per_page', size: '50' }), 'rest')).toEqual([])
  })

  it('décalage : paramètre, paramètre de taille et taille requis', () => {
    expect(checkPagination(withMode(NO_PAGINATION, 'offset'), 'rest')).toEqual([])
    expect(checkPagination(draft({ mode: 'offset', param: 'offset' }), 'rest')).toEqual(['size_param', 'size'])
    expect(checkPagination(draft({ mode: 'offset', param: 'offset', sizeParam: 'limit', size: '10001' }), 'rest')).toEqual([
      'size',
    ])
  })

  it('curseur : chemin du curseur et paramètre requis ; chemin mal formé refusé', () => {
    expect(checkPagination(draft({ mode: 'cursor', param: 'cursor', cursor: 'meta.next' }), 'rest')).toEqual([])
    expect(checkPagination(draft({ mode: 'cursor', param: 'cursor', cursor: '' }), 'rest')).toEqual(['cursor'])
    expect(checkPagination(draft({ mode: 'cursor', param: 'cursor', cursor: 'meta..next' }), 'rest')).toEqual(['cursor'])
    expect(checkPagination(draft({ mode: 'cursor', param: 'cursor', cursor: 'meta.next', items: 'a.' }), 'rest')).toEqual([
      'items',
    ])
  })

  it('Link : seul le nombre maximal de pages se règle, 1 à 1000', () => {
    expect(checkPagination(draft({ mode: 'link' }), 'rest')).toEqual([])
    expect(checkPagination(draft({ mode: 'link', maxPages: '0' }), 'rest')).toEqual(['max_pages'])
    expect(checkPagination(draft({ mode: 'link', maxPages: '1001' }), 'rest')).toEqual(['max_pages'])
    expect(checkPagination(draft({ mode: 'link', maxPages: '1000' }), 'rest')).toEqual([])
    expect(checkPagination(draft({ mode: 'link', maxPages: 'beaucoup' }), 'rest')).toEqual(['max_pages'])
  })

  it('« Aucune » avec un chemin des éléments (décision du 3 décembre) : seul le chemin est vérifié', () => {
    expect(checkPagination(draft({ items: 'items' }), 'rest')).toEqual([])
    expect(checkPagination(draft({ items: 'pays.nodes' }), 'graphql')).toEqual([])
    expect(checkPagination(draft({ items: 'a..b' }), 'rest')).toEqual(['items'])
    expect(checkPagination(draft({ items: 'a.' }), 'graphql')).toEqual(['items'])
    // Les champs des autres modes ne comptent pas.
    expect(checkPagination(draft({ items: 'items', maxPages: '0', size: 'x' }), 'rest')).toEqual([])
  })

  it('Relay : chemin des éléments et de pageInfo requis, variable au nom GraphQL', () => {
    const relay = draft({ mode: 'relay', items: 'pays.nodes', pageInfo: 'pays.pageInfo' })
    expect(checkPagination(relay, 'graphql')).toEqual([])
    expect(checkPagination({ ...relay, items: '' }, 'graphql')).toEqual(['items'])
    expect(checkPagination({ ...relay, pageInfo: '' }, 'graphql')).toEqual(['page_info'])
    expect(checkPagination({ ...relay, variable: '1après' }, 'graphql')).toEqual(['variable'])
  })
})

describe('paginationDocument : les seules clés du mode, comme le serveur', () => {
  it('« Aucune » : rien, sauf le chemin des éléments s’il est renseigné', () => {
    expect(paginationDocument(NO_PAGINATION)).toBeNull()
    expect(paginationDocument(draft({ items: '  ' }))).toBeNull()
    expect(paginationDocument(draft({ items: ' items ', param: 'page', size: '5' }))).toEqual({ mode: 'none', items: 'items' })
  })

  it('chaque mode écrit ses clés, nombres compris', () => {
    expect(paginationDocument(draft({ mode: 'page', items: ' items ', param: 'page', first: '0' }))).toEqual({
      mode: 'page',
      items: 'items',
      param: 'page',
      first: 0,
      max_pages: 100,
    })
    expect(paginationDocument(draft({ mode: 'page', param: 'page', sizeParam: 'per_page', size: '2' }))).toEqual({
      mode: 'page',
      items: '',
      param: 'page',
      first: 1,
      size_param: 'per_page',
      size: 2,
      max_pages: 100,
    })
    expect(paginationDocument(draft({ mode: 'offset', param: 'offset', sizeParam: 'limit', size: '50', maxPages: '7' }))).toEqual({
      mode: 'offset',
      items: '',
      param: 'offset',
      size_param: 'limit',
      size: 50,
      max_pages: 7,
    })
    expect(paginationDocument(draft({ mode: 'cursor', items: 'items', cursor: 'next', param: 'cursor' }))).toEqual({
      mode: 'cursor',
      items: 'items',
      cursor: 'next',
      param: 'cursor',
      max_pages: 100,
    })
    expect(paginationDocument(draft({ mode: 'link' }))).toEqual({ mode: 'link', items: '', max_pages: 100 })
    expect(paginationDocument(draft({ mode: 'relay', items: 'pays.nodes', pageInfo: 'pays.pageInfo', variable: '' }))).toEqual({
      mode: 'relay',
      items: 'pays.nodes',
      page_info: 'pays.pageInfo',
      variable: 'after',
      max_pages: 100,
    })
  })

  it('relu de la déclaration, le réglage redonne le même document', () => {
    const saved = { mode: 'offset', items: 'data', param: 'offset', size_param: 'limit', size: 25, max_pages: 300 }
    expect(paginationDocument(paginationDraftOf(saved))).toEqual(saved)
    expect(samePagination(paginationDocument(paginationDraftOf(saved)), saved)).toBe(true)
    expect(paginationDraftOf(null)).toEqual(NO_PAGINATION)
    expect(paginationDraftOf({ mode: 'none' })).toEqual(NO_PAGINATION)
    // « Aucune » garde son chemin des éléments, relu et réécrit à l'identique.
    const none = { mode: 'none', items: 'pays.nodes' }
    expect(paginationDraftOf(none)).toEqual({ ...NO_PAGINATION, items: 'pays.nodes' })
    expect(paginationDocument(paginationDraftOf(none))).toEqual(none)
    expect(samePagination(null, undefined)).toBe(true)
    expect(samePagination(saved, { ...saved, size: 26 })).toBe(false)
  })
})

describe('withMode : les valeurs courantes du mode sont proposées', () => {
  it('ce qui est tapé est gardé', () => {
    expect(withMode(NO_PAGINATION, 'page').param).toBe('page')
    expect(withMode(NO_PAGINATION, 'offset')).toMatchObject({ param: 'offset', sizeParam: 'limit', size: '50' })
    expect(withMode(NO_PAGINATION, 'cursor').param).toBe('cursor')
    expect(withMode(draft({ param: 'p' }), 'page').param).toBe('p')
    expect(withMode(draft({ variable: '' }), 'relay').variable).toBe('after')
  })
})

describe('firstPageRequest : la requête de la première page, comme le serveur', () => {
  it('« Aucune », curseur, Link : la requête telle quelle', () => {
    expect(firstPageRequest(REQUEST, null)).toBe(REQUEST)
    expect(firstPageRequest(REQUEST, { mode: 'none', items: 'items' })).toBe(REQUEST)
    expect(firstPageRequest(REQUEST, { mode: 'link', items: '', max_pages: 100 })).toBe(REQUEST)
    expect(firstPageRequest(REQUEST, { mode: 'cursor', items: '', cursor: 'next', param: 'cursor', max_pages: 100 })).toBe(
      REQUEST,
    )
  })

  it('numéro de page : la première valeur, la taille remplace celle déjà écrite à sa place', () => {
    const out = firstPageRequest(REQUEST, { mode: 'page', items: '', param: 'page', first: 0, size_param: 'limit', size: 2 })
    expect(out.query).toEqual([
      ['limit', '2'],
      ['page', '0'],
    ])
    expect(out.path).toBe(REQUEST.path)
  })

  it('décalage : 0 ; un paramètre déjà écrit est remplacé à sa place, une seule fois', () => {
    // Le chemin ne porte jamais de paramètres (ticket 06e4a2f2) : ils sont tous dans query.
    const out = firstPageRequest(
      {
        ...REQUEST,
        query: [
          ['offset', '40'],
          ['tri', 'nom'],
          ['offset', '80'],
        ],
      },
      { mode: 'offset', items: '', param: 'offset', size_param: 'limit', size: 50 },
    )
    expect(out.path).toBe('/v1/pays')
    expect(out.query).toEqual([
      ['offset', '0'],
      ['tri', 'nom'],
      ['limit', '50'],
    ])
  })
})
