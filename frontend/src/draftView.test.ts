import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { mergeViewBeforeWrite, onAutoMerged, readDraftView, withDraftView, writeDraftView } from './draftView'

describe('withDraftView', () => {
  it('n’exclut que les routes du brouillon, pas une source dont le slug commence par « draft »', () => {
    writeDraftView('b1', 'published')
    expect(withDraftView('/api/spaces/s1/branches/b1/sources/draft-api/collections', 'GET')).toBe(
      '/api/spaces/s1/branches/b1/sources/draft-api/collections?view=published',
    )
    expect(withDraftView('/api/spaces/s1/branches/b1/draft/impacts', 'GET')).toBe('/api/spaces/s1/branches/b1/draft/impacts')
    window.localStorage.clear()
  })

  it('une lecture qui nomme sa vue la garde (ticket 417b9411 : resynchroniser sur le brouillon)', () => {
    writeDraftView('b1', 'published')
    const hydrate = '/api/spaces/s1/branches/b1/cartographie/modeles/m/hydrate'
    expect(withDraftView(`${hydrate}?view=merged`, 'GET')).toBe(`${hydrate}?view=merged`)
    expect(withDraftView(`${hydrate}?x=1&view=published`, 'GET')).toBe(`${hydrate}?x=1&view=published`)
    expect(withDraftView(`${hydrate}?preview=1`, 'GET')).toBe(`${hydrate}?preview=1&view=published`)
    window.localStorage.clear()
  })
})

describe('withDraftView : une lecture faite en POST suit la vue choisie (ticket edb24b54)', () => {
  const B = '/api/spaces/s1/branches/b1'
  afterEach(() => window.localStorage.clear())

  it('en vue « Publiée », une lecture POST porte view=published', () => {
    writeDraftView('b1', 'published')
    expect(withDraftView(`${B}/referentiels/devises/valeurs/verification`, 'POST')).toBe(
      `${B}/referentiels/devises/valeurs/verification?view=published`,
    )
    expect(withDraftView(`${B}/referentiels/x/imports/y/apercu?q=FR`, 'POST')).toBe(
      `${B}/referentiels/x/imports/y/apercu?q=FR&view=published`,
    )
    expect(withDraftView(`${B}/sources/git-api/openapi-search`, 'POST')).toBe(
      `${B}/sources/git-api/openapi-search?view=published`,
    )
  })

  it('une écriture POST, PUT ou DELETE ne porte jamais view=published', () => {
    writeDraftView('b1', 'published')
    expect(withDraftView(`${B}/cartographie/types`, 'POST')).toBe(`${B}/cartographie/types`)
    expect(withDraftView(`${B}/referentiels/x/valeurs/verification`, 'PUT')).toBe(
      `${B}/referentiels/x/valeurs/verification`,
    )
    expect(withDraftView(`${B}/contrats/CTR-X/versions/analyser`, 'DELETE')).toBe(
      `${B}/contrats/CTR-X/versions/analyser`,
    )
  })

  it('en vue « Fusionnée » ou « Brouillon », la lecture POST ne change pas', () => {
    for (const mode of ['merged', 'draft'] as const) {
      writeDraftView('b1', mode)
      expect(withDraftView(`${B}/cartographie/processus/verifier`, 'POST')).toBe(`${B}/cartographie/processus/verifier`)
    }
  })

  it('une lecture POST qui nomme sa vue la garde, sans doublon', () => {
    writeDraftView('b1', 'published')
    const path = `${B}/cartographie/voisinage/hydrate?view=merged`
    expect(withDraftView(path, 'POST')).toBe(path)
    const already = `${B}/cartographie/voisinage/hydrate?view=published`
    expect(withDraftView(already, 'POST')).toBe(already)
  })

  it('les routes du brouillon lui-même restent inchangées', () => {
    writeDraftView('b1', 'published')
    expect(withDraftView(`${B}/draft/apercu`, 'POST')).toBe(`${B}/draft/apercu`)
  })
})

describe('mergeViewBeforeWrite (bug a512d8c3)', () => {
  it('la première écriture vers une branche repasse sa vue en « Fusionnée »', () => {
    const seen: string[] = []
    const stop = onAutoMerged((b) => seen.push(b))
    writeDraftView('b1', 'published')
    // Lectures, aperçus et essais ne changent rien.
    expect(mergeViewBeforeWrite('/api/spaces/s1/branches/b1/cartographie/types', 'GET')).toBe(false)
    expect(mergeViewBeforeWrite('/api/spaces/s1/branches/b1/cartographie/types/apercu', 'POST')).toBe(false)
    expect(mergeViewBeforeWrite('/api/spaces/s1/branches/b1/referentiels/x/imports/y/essai', 'POST')).toBe(false)
    // Les routes du brouillon lui-même non plus.
    expect(mergeViewBeforeWrite('/api/spaces/s1/branches/b1/draft/merge', 'POST')).toBe(false)
    expect(readDraftView('b1')).toBe('published')
    // Une vraie écriture : la vue change, une seule fois.
    expect(mergeViewBeforeWrite('/api/spaces/s1/branches/b1/cartographie/types', 'POST')).toBe(true)
    expect(readDraftView('b1')).toBe('merged')
    expect(mergeViewBeforeWrite('/api/spaces/s1/branches/b1/cartographie/types', 'POST')).toBe(false)
    expect(seen).toEqual(['b1'])
    stop()
    window.localStorage.clear()
  })
})

describe('mergeViewBeforeWrite : les POST qui ne font que lire laissent la vue (ticket 8c590ff2)', () => {
  const B = '/api/spaces/s1/branches/b1'
  beforeEach(() => writeDraftView('b1', 'published'))
  afterEach(() => window.localStorage.clear())

  // Recensement des POST de lecture vers une branche (routes du serveur relues : « rien
  // n'est écrit ») ; tout autre POST vers une branche est tenu pour une écriture.
  it.each([
    `${B}/referentiels/pays/valeurs/verification`,
    `${B}/referentiels/pays/imports/api/graphql/verification`,
    `${B}/referentiels/pays/imports/api/rest/tester`,
    `${B}/referentiels/pays/imports/api/graphql/tester`,
    `${B}/cartographie/types/serveur/imports/api/rest/tester`,
    `${B}/contrats/CTR-X/versions/analyser`,
    `${B}/contrats/CTR-X/versions/url/analyser`,
    `${B}/contrats-imports/analyser`,
    `${B}/cartographie/processus/verifier`,
    `${B}/cartographie/decisions/verifier`,
    `${B}/cartographie/sequences/verifier`,
    `${B}/sources/git-api/openapi-search`,
    `${B}/sources/git-api/diagrams-search`,
    `${B}/cartographie/objets/relies`,
  ])('lecture %s : vue inchangée', (path) => {
    expect(mergeViewBeforeWrite(path, 'POST')).toBe(false)
    expect(readDraftView('b1')).toBe('published')
  })

  it.each([
    `${B}/cartographie/types/apercu`,
    `${B}/referentiels/x/imports/y/apercu?q=FR&colonne=Pays`,
    `${B}/referentiels/x/imports/y/essai`,
    `${B}/raw-explorer/relation-profiles/preview?source=crm`,
    `${B}/referentiels/x/imports/y/resoudre`,
  ])('mots déjà exemptés, avec ou sans paramètres : %s', (path) => {
    expect(mergeViewBeforeWrite(path, 'POST')).toBe(false)
    expect(readDraftView('b1')).toBe('published')
  })

  it.each([
    ['PUT', `${B}/referentiels/pays/valeurs`],
    ['POST', `${B}/referentiels/pays/imports/api/import`],
    ['PUT', `${B}/contrats/CTR-X/versions/v2`],
    ['POST', `${B}/contrats/CTR-X/versions/v2/rafraichir`],
    // Un objet nommé comme un mot de l'exception reste une écriture (méthode regardée).
    ['PUT', `${B}/contrats/CTR-X/versions/analyser`],
    ['DELETE', `${B}/referentiels/verification`],
    ['DELETE', `${B}/referentiels/apercu`],
  ])('écriture %s %s : la vue passe en « Fusionnée », les abonnés sont prévenus', (method, path) => {
    const seen: string[] = []
    const stop = onAutoMerged((b) => seen.push(b))
    expect(mergeViewBeforeWrite(path, method)).toBe(true)
    expect(readDraftView('b1')).toBe('merged')
    expect(seen).toEqual(['b1'])
    stop()
  })
})

// Décision de Gael (ticket 8c590ff2) : « Vérifier maintenant » la surveillance d'une source
// est une lecture ; la vue choisie ne change pas.
describe('mergeViewBeforeWrite : « Vérifier maintenant » la surveillance (décision de Gael, ticket 8c590ff2)', () => {
  const B = '/api/spaces/s1/branches/b1'
  beforeEach(() => writeDraftView('b1', 'published'))
  afterEach(() => window.localStorage.clear())

  it.each([`${B}/sources/git-api/watch/check`, `${B}/sources/git%20api/watch/check?force=1`])(
    'POST %s : vue « Publiée » gardée',
    (path) => {
      expect(mergeViewBeforeWrite(path, 'POST')).toBe(false)
      expect(readDraftView('b1')).toBe('published')
    },
  )

  it.each([
    ['PUT', `${B}/sources/git-api/watch/check`],
    ['POST', `${B}/sources/check`],
    ['POST', `${B}/sources/git-api/watch/check/autre`],
  ])('%s %s : reste une écriture, la vue passe en « Fusionnée »', (method, path) => {
    expect(mergeViewBeforeWrite(path, method)).toBe(true)
    expect(readDraftView('b1')).toBe('merged')
  })
})

// Ticket E6 (epic 0dcc66bc) : le voisinage d'un objet (hydraté ou exporté) et le plan d'une
// association de contrats sont des lectures ; la vue « Publiée » y tient.
describe('mergeViewBeforeWrite : voisinage et plan d\'association (ticket E6)', () => {
  const B = '/api/spaces/s1/branches/b1'
  beforeEach(() => writeDraftView('b1', 'published'))
  afterEach(() => window.localStorage.clear())

  it.each([
    `${B}/cartographie/voisinage/hydrate`,
    `${B}/cartographie/voisinage/export`,
    `${B}/contrats/associer/plan`,
    `${B}/cartographie/voisinage/hydrate?x=1`,
    `${B}/cartographie/voisinage/export?x=1`,
    `${B}/contrats/associer/plan?x=1`,
  ])('POST %s : vue « Publiée » gardée', (path) => {
    expect(mergeViewBeforeWrite(path, 'POST')).toBe(false)
    expect(readDraftView('b1')).toBe('published')
  })

  it.each([
    ['POST', `${B}/contrats/associer`],
    ['PUT', `${B}/contrats/associer/plan`],
    ['DELETE', `${B}/contrats/associer/plan`],
    ['PUT', `${B}/cartographie/voisinage/hydrate`],
    ['DELETE', `${B}/cartographie/voisinage/export`],
    ['POST', `${B}/cartographie/voisinage/export/autre`],
  ])('%s %s : reste une écriture, la vue passe en « Fusionnée »', (method, path) => {
    expect(mergeViewBeforeWrite(path, method)).toBe(true)
    expect(readDraftView('b1')).toBe('merged')
  })
})

// Ticket c15d4366 : le chemin de gouvernance développé (`governancePath`) est un chemin de
// branche comme un autre ; `apiFetch` le donne désormais tel quel (voir apiClient.test.ts).
describe('mergeViewBeforeWrite : chemin de gouvernance développé (ticket c15d4366)', () => {
  afterEach(() => window.localStorage.clear())

  it('un POST de gouvernance bascule la vue, un GET non', () => {
    writeDraftView('b1', 'published')
    expect(mergeViewBeforeWrite('/api/spaces/s1/branches/b1/governance/tags', 'GET')).toBe(false)
    expect(readDraftView('b1')).toBe('published')
    expect(mergeViewBeforeWrite('/api/spaces/s1/branches/b1/governance/tags', 'POST')).toBe(true)
    expect(readDraftView('b1')).toBe('merged')
  })
})
