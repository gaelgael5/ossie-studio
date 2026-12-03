import type { TFunction } from 'i18next'
import { describe, expect, it } from 'vitest'
import { linkTargets, withDerivedLinks, withLinkPatch, withoutDerivedLinks } from './sequenceLinks'

// Le `link` d'urban-sequence, vue calculée des clés `objet` et `flux` d'Ossie (ticket 481c0dc1).

const t = ((key: string, o: Record<string, string>) =>
  key === 'cartoSeqFlowChoice' ? `${o.name} (${o.source} → ${o.target})` : `${o.name} · ${o.type}`) as unknown as TFunction

const targets = linkTargets([
  { ref: 'application/APP-A', cle: 'APP-A', nom: 'Appli A', type: 'application', type_label: 'Application' },
  { ref: 'flux/FLX-1', cle: 'FLX-1', nom: 'Commande', type: 'flux', type_label: 'Flux', source_name: 'Appli A', target_name: 'ERP' },
])

describe('marqueur de lien d’une séquence', () => {
  it('à l’ouverture, chaque élément relié reçoit son link ; une référence introuvable n’en reçoit pas', () => {
    const extend = {
      version: 1,
      nom: 'S',
      items: {
        A: { objet: 'application/APP-A', description: 'texte' },
        'm-1': { flux: 'flux/FLX-1' },
        'm-2': { flux: 'flux/FLX-DISPARU' },
        B: {},
      },
    }
    const out = withDerivedLinks(t, extend, targets) as { items: Record<string, Record<string, unknown>> }
    expect(out.items.A).toEqual({ objet: 'application/APP-A', description: 'texte', link: { ref: 'application/APP-A', label: 'Appli A · Application' } })
    expect(out.items['m-1'].link).toEqual({ ref: 'flux/FLX-1', label: 'Commande (Appli A → ERP)' })
    expect(out.items['m-2']).toEqual({ flux: 'flux/FLX-DISPARU' })
    expect(out.items.B).toEqual({})
    // L'annexe d'origine n'est pas touchée.
    expect(extend.items.A).not.toHaveProperty('link')
  })

  it('à l’enregistrement, les link calculés partent, celui d’un autre outil reste', () => {
    const out = withoutDerivedLinks({
      version: 1,
      items: {
        A: { objet: 'application/APP-A', link: { ref: 'application/APP-A', label: 'vieux nom' } },
        B: { link: { ref: 'autre/X', label: 'Autre' } },
        C: { objet: 'application/APP-A', link: { ref: 'autre/Y' } },
        D: { link: null },
      },
    }) as { items: Record<string, unknown> }
    expect(out.items).toEqual({
      A: { objet: 'application/APP-A' },
      B: { link: { ref: 'autre/X', label: 'Autre' } },
      C: { objet: 'application/APP-A', link: { ref: 'autre/Y' } },
      D: {},
    })
  })

  it('une modification de objet ou flux emporte son link ; un retrait emporte link: null', () => {
    expect(withLinkPatch(t, { objet: 'application/APP-A' }, targets)).toEqual({
      objet: 'application/APP-A',
      link: { ref: 'application/APP-A', label: 'Appli A · Application' },
    })
    expect(withLinkPatch(t, { flux: null }, targets)).toEqual({ flux: null, link: null })
    expect(withLinkPatch(t, { description: 'x' }, targets)).toEqual({ description: 'x' })
  })
})
