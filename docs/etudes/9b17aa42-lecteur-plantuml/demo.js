// Démonstration de l'étude 9b17aa42 sur trois diagrammes réels.
// Colonne de gauche : la piste recommandée (moteur officiel @plantuml/core dans le
// navigateur, via lecteur-plantuml.js). Colonne de droite : la piste « traduire », pour
// comparaison (urban-sequence pour la séquence, Mermaid pour le C4 et les composants).
// Les avertissements de chaque piste sont affichés au-dessus de son rendu.

import { lire } from './lecteur-plantuml.js'
import { c4VersMermaid } from './traducteurs/c4-vers-mermaid.js'
import { composantsVersMermaid } from './traducteurs/composants-vers-mermaid.js'
import { surveillerReseau } from './reseau.js'

const CHEMINS = { base: './node_modules/@plantuml/core/', stdlib: './vendor/' }

const CAS = [
  {
    titre: '1. Séquence : parcours OAuth d\'un service d\'identité',
    fichier: 'diagrammes/sequence-govuk-address-api.puml',
    source: 'govuk-one-login/ipv-cri-address-api, doc/api.puml',
    url: 'https://github.com/govuk-one-login/ipv-cri-address-api/blob/main/doc/api.puml',
    licence: 'MIT',
    traduction: 'urban-sequence (fromPlantUml, puis son propre dessin toSvg)',
    traduire: async (texte) => {
      const us = await import('./liens/urban-sequence/urban-sequence.js')
      const r = us.fromPlantUml(texte)
      return {
        // Le message d'urban-sequence commence déjà par « ligne N » : on ne le répète pas.
        avertissements: r.warnings.map((w) => ({ ligne: w.line, message: w.message.replace(/^ligne \d+ /, '') })),
        texteTraduit: r.mermaid,
        svg: us.toSvg(r.mermaid),
      }
    },
  },
  {
    titre: '2. C4 : diagramme de conteneurs « Internet Banking System »',
    fichier: 'diagrammes/c4-bigbank-container.puml',
    source: 'plantuml-stdlib/C4-PlantUML, samples/C4_Container Diagram Sample - bigbankplc.puml',
    url: 'https://github.com/plantuml-stdlib/C4-PlantUML/blob/master/samples/C4_Container%20Diagram%20Sample%20-%20bigbankplc.puml',
    licence: 'MIT',
    traduction: 'Mermaid C4Container (prototype c4-vers-mermaid.js)',
    traduire: async (texte) => {
      const r = c4VersMermaid(texte)
      return { avertissements: r.avertissements, texteTraduit: r.mermaid, svg: await mermaidSvg(r.mermaid) }
    },
  },
  {
    titre: '3. Composants : blocs de construction d\'une application (vue arc42)',
    fichier: 'diagrammes/composants-pitstop-building-blocks.puml',
    source: 'EdwinVW/pitstop, docs/arc42/diagrams/05-building-blocks-L1.puml',
    url: 'https://github.com/EdwinVW/pitstop/blob/main/docs/arc42/diagrams/05-building-blocks-L1.puml',
    licence: 'Apache-2.0',
    traduction: 'Mermaid flowchart (prototype composants-vers-mermaid.js)',
    traduire: async (texte) => {
      const r = composantsVersMermaid(texte)
      return { avertissements: r.avertissements, texteTraduit: r.mermaid, svg: await mermaidSvg(r.mermaid) }
    },
  },
]

let mermaidPret = null
let compteur = 0
async function mermaidSvg(source) {
  mermaidPret ??= import('./liens/mermaid/mermaid.esm.min.mjs').then(({ default: m }) => {
    // Mêmes réglages que frontend/src/components/mermaidRender.ts.
    m.initialize({ startOnLoad: false, securityLevel: 'strict', suppressErrorRendering: true })
    return m
  })
  const m = await mermaidPret
  compteur += 1
  return (await m.render(`demo-mermaid-${compteur}`, source)).svg
}

function el(tag, attrs = {}, ...enfants) {
  const e = document.createElement(tag)
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v)
  for (const c of enfants) e.append(c)
  return e
}

function blocAvertissements(titre, avertissements) {
  const div = el('div', { class: 'avert' + (avertissements.length === 0 ? ' vide' : '') })
  div.append(el('h4', {}, `${titre} (${avertissements.length})`))
  if (avertissements.length === 0) {
    div.append(el('p', {}, 'Aucun.'))
  } else {
    const ul = el('ul')
    for (const a of avertissements) ul.append(el('li', {}, a.ligne ? `ligne ${a.ligne} : ${a.message}` : a.message))
    div.append(ul)
  }
  return div
}

function details(resume, texte) {
  const d = el('details')
  d.append(el('summary', {}, resume), el('pre', {}, texte))
  return d
}

async function afficherCas(cas, conteneur, rapport) {
  const texte = await (await fetch(cas.fichier)).text()
  const art = el('article', { class: 'cas' })
  const lien = el('a', { href: cas.url }, cas.source)
  art.append(el('header', {}, el('h2', {}, cas.titre),
    el('p', { class: 'source' }, 'Source : ', lien, ` · licence ${cas.licence} · copie locale `, el('code', {}, cas.fichier))))
  const pistes = el('div', { class: 'pistes' })
  art.append(pistes)
  art.append(details('Texte source PlantUML', texte))
  conteneur.append(art)

  // Piste recommandée : le moteur officiel.
  const gauche = el('section', { class: 'piste recommandee' })
  gauche.append(el('h3', {}, el('span', { class: 'etiquette' }, 'RECOMMANDÉE'), 'Moteur officiel PlantUML dans le navigateur (@plantuml/core 1.2026.10)'))
  pistes.append(gauche)
  const lu = await lire(texte, CHEMINS)
  gauche.append(el('p', { class: 'meta' }, `rendu en ${lu.ms} ms`))
  gauche.append(blocAvertissements('Avertissements de lecture', lu.avertissements))
  const rendu = el('div', { class: 'rendu' })
  if (lu.svg) rendu.innerHTML = lu.svg
  else rendu.append(el('p', { class: 'erreur' }, `Non rendu : ${lu.erreur}. Le texte source est affiché sous les deux colonnes.`))
  gauche.append(rendu)

  // Piste de comparaison : la traduction.
  const droite = el('section', { class: 'piste traduction' })
  droite.append(el('h3', {}, el('span', { class: 'etiquette' }, 'COMPARAISON'), `Traduction vers ${cas.traduction}`))
  pistes.append(droite)
  let tr
  try {
    const t0 = performance.now()
    tr = await cas.traduire(texte)
    tr.ms = Math.round(performance.now() - t0)
  } catch (e) {
    tr = { avertissements: [], erreur: String(e && e.message || e), ms: 0 }
  }
  droite.append(el('p', { class: 'meta' }, `traduit et rendu en ${tr.ms} ms`))
  droite.append(blocAvertissements('Avertissements de traduction', tr.avertissements))
  const rendu2 = el('div', { class: 'rendu' })
  if (tr.svg) rendu2.innerHTML = tr.svg
  else rendu2.append(el('p', { class: 'erreur' }, `Non rendu : ${tr.erreur}`))
  droite.append(rendu2)
  if (tr.texteTraduit) droite.append(details('Texte traduit', tr.texteTraduit))

  rapport.push({
    cas: cas.titre,
    moteur: { rendu: !!lu.svg, ms: lu.ms, avertissements: lu.avertissements, erreur: lu.erreur ?? null },
    traduction: { rendu: !!tr.svg, ms: tr.ms, avertissements: tr.avertissements.length, erreur: tr.erreur ?? null },
  })
}

const exterieures = surveillerReseau(document.getElementById('reseau'))
const rapport = []
const conteneur = document.getElementById('cas')
for (const cas of CAS) {
  try {
    await afficherCas(cas, conteneur, rapport)
  } catch (e) {
    conteneur.append(el('p', { class: 'erreur' }, `${cas.titre} : ${e && e.message || e}`))
    rapport.push({ cas: cas.titre, erreur: String(e && e.message || e) })
  }
}
window.__rapport = { cas: rapport, requetes_exterieures: exterieures() }
window.__fini = true
