// Banc des genres de l'étude 9b17aa42 : chaque genre PlantUML du tableau du ticket, sur un
// diagramme réel (corpus/), passé au lecteur recommandé (moteur officiel dans le
// navigateur). Le tableau de synthèse dit ce qui est rendu, ce qui ne l'est pas, et pourquoi.

import { lire } from './lecteur-plantuml.js'
import { surveillerReseau } from './reseau.js'

const CHEMINS = { base: './node_modules/@plantuml/core/', stdlib: './vendor/' }

function el(tag, attrs = {}, ...enfants) {
  const e = document.createElement(tag)
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v)
  for (const c of enfants) e.append(c)
  return e
}

const exterieures = surveillerReseau(document.getElementById('reseau'))
const corpus = await (await fetch('corpus/sources.json')).json()
const corps = document.querySelector('#synthese tbody')
const vignettes = document.getElementById('vignettes')
const rapport = []

for (const c of corpus) {
  const texte = await (await fetch(c.fichier)).text()
  let lu
  try {
    lu = await lire(texte, CHEMINS)
  } catch (e) {
    lu = { erreur: String(e && e.message || e), avertissements: [], ms: 0 }
  }
  // Le texte rendu tel quel (formule LaTeX non composée) compte comme « partiel ».
  const brut = lu.svg && c.genre === 'formules' && lu.svg.includes(texte.split('\n')[1].trim().slice(0, 12))
  const etat = lu.svg ? (brut ? 'partiel' : 'ok') : 'ko'
  const tr = el('tr')
  const lien = c.url ? el('a', { href: c.url }, c.source) : c.source
  tr.append(
    el('td', {}, c.libelle),
    el('td', {}, lien, el('br'), el('span', { class: 'meta' }, c.licence)),
    el('td', { class: etat }, etat === 'ok' ? 'rendu' : etat === 'partiel' ? 'partiel : texte brut' : `non rendu : ${lu.erreur}`),
    el('td', { class: 'meta' }, `${lu.ms} ms`),
    el('td', {}, lu.avertissements.length ? lu.avertissements.map((a) => `l.${a.ligne} ${a.message}`).join(' · ') : '—'),
  )
  corps.append(tr)
  const art = el('article', { class: 'cas' })
  art.append(el('h3', {}, c.libelle))
  const v = el('div', { class: 'vignette rendu' })
  if (lu.svg) v.innerHTML = lu.svg
  else {
    // Repli prévu : le message, puis le texte source tel quel.
    v.classList.remove('vignette')
    v.append(el('p', { class: 'erreur' }, `Diagramme non rendu : ${lu.erreur}. Texte source :`))
    const pre = el('pre', { class: 'source-repli' }, texte.split('\n').slice(0, 14).join('\n'))
    v.append(pre)
  }
  art.append(v)
  vignettes.append(art)
  rapport.push({ genre: c.genre, etat, ms: lu.ms, erreur: lu.erreur ?? null, avertissements: lu.avertissements })
}

window.__rapport = { genres: rapport, requetes_exterieures: exterieures() }
window.__fini = true
