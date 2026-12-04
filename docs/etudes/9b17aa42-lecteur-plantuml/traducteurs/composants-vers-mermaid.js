// Prototype de la piste « traduire » : diagramme de composants PlantUML → Mermaid
// flowchart (étude 9b17aa42). Sert à COMPARER avec le moteur officiel ; ce n'est pas la
// piste recommandée. Fonction pure : texte → { mermaid, avertissements }. Chaque ligne non
// reprise produit un avertissement (ligne, motif) : aucune perte silencieuse.

// Conteneurs PlantUML (avec accolade) → sous-graphes Mermaid.
const CONTENEURS = 'package|node|folder|frame|cloud|rectangle|database|component|card|storage|namespace|together'
// Feuilles nommées par un mot-clé → forme Mermaid.
const FORMES = {
  component: (id, l) => `${id}["${l}"]`,
  database: (id, l) => `${id}[("${l}")]`,
  queue: (id, l) => `${id}[["${l}"]]`,
  interface: (id, l) => `${id}(("${l}"))`,
  actor: (id, l) => `${id}(["${l}"])`,
  person: (id, l) => `${id}(["${l}"])`,
  node: (id, l) => `${id}["${l}"]`,
  cloud: (id, l) => `${id}(["${l}"])`,
  artifact: (id, l) => `${id}["${l}"]`,
  file: (id, l) => `${id}["${l}"]`,
  storage: (id, l) => `${id}[("${l}")]`,
  card: (id, l) => `${id}["${l}"]`,
  agent: (id, l) => `${id}["${l}"]`,
  rectangle: (id, l) => `${id}["${l}"]`,
  boundary: (id, l) => `${id}["${l}"]`,
}
const NOM = String.raw`"[^"]+"|\[[^\]]+\]|\(\)\s*"[^"]+"|\(\)\s*[\w.]+|[\w.]+`

function libelle(brut) {
  return brut.replace(/^\(\)\s*/, '').replace(/^["[]|["\]]$/g, '').replace(/\\n/g, '<br/>').replace(/"/g, "'")
}

function identifiant(brut) {
  return 'n_' + brut.replace(/^\(\)\s*/, '').replace(/[^A-Za-z0-9]+/g, '_').replace(/^_|_$/g, '')
}

/**
 * Traduit un diagramme de composants (ou de déploiement simple) en Mermaid flowchart.
 * @param {string} texte source PlantUML
 * @returns {{ mermaid: string, avertissements: {ligne: number, message: string}[] }}
 */
export function composantsVersMermaid(texte) {
  const lignes = texte.split(/\r\n|\r|\n/)
  const avertissements = []
  const avertir = (ligne, message) => avertissements.push({ ligne, message })
  let direction = 'TB'
  const corps = []
  const alias = new Map() // nom PlantUML (alias ou libellé) → id Mermaid
  const declares = new Set()
  let profondeur = 0
  let blocIgnore = null // { fin: RegExp, motif }

  /** Id Mermaid d'une extrémité ; déclare au passage un composant cité en ligne. */
  function noeud(brut, pad) {
    const cle = brut.trim()
    if (alias.has(cle)) return alias.get(cle)
    const id = identifiant(cle)
    alias.set(cle, id)
    if (!declares.has(id)) {
      declares.add(id)
      const forme = /^\(\)/.test(cle) ? FORMES.interface : FORMES.component
      corps.push(pad + forme(id, libelle(cle)))
    }
    return id
  }

  lignes.forEach((brute, i) => {
    const n = i + 1
    const l = brute.trim()
    const pad = '  '.repeat(profondeur + 1)
    if (blocIgnore) {
      if (blocIgnore.fin.test(l)) blocIgnore = null
      return
    }
    if (l === '' || l.startsWith("'") || /^@(start|end)uml/.test(l)) return
    if (/^left to right direction$/i.test(l)) { direction = 'LR'; return }
    if (/^top to bottom direction$/i.test(l)) { direction = 'TB'; return }
    if (/^skinparam\b.*\{\s*$/i.test(l)) {
      avertir(n, `bloc skinparam non repris (style)`)
      blocIgnore = { fin: /^\}$/ }
      return
    }
    if (/^skinparam\b/i.test(l)) { avertir(n, `non repris (style) : ${l}`); return }
    if (/^(legend|note)\b/i.test(l) && !/:/.test(l)) {
      avertir(n, `${l.split(/\s/)[0]} non repris (bloc ignoré)`)
      blocIgnore = { fin: /^end\s*(legend|note)$/i }
      return
    }
    if (/^(note|hide|show|title|header|footer|caption|!)/i.test(l)) {
      avertir(n, `non repris : ${l}`)
      return
    }
    if (l === '}') {
      if (profondeur > 0) { profondeur -= 1; corps.push('  '.repeat(profondeur + 1) + 'end') }
      return
    }
    // Conteneur : package "Nom" {   /   node Nom as N {
    const cont = l.match(new RegExp(String.raw`^(${CONTENEURS})\s+(${NOM})?(?:\s+as\s+([\w.]+))?\s*(<<[^>]+>>)?\s*(#\S+)?\s*\{$`, 'i'))
    if (cont) {
      const [, mot, nom = '', al, stereo, couleur] = cont
      const id = identifiant((al ?? nom) || `${mot}_${n}`)
      if (al) alias.set(al, id)
      if (nom) alias.set(nom.trim(), id)
      corps.push(`${pad}subgraph ${id}["${libelle(nom || ' ')}"]`)
      if (mot.toLowerCase() !== 'package') avertir(n, `${mot} rendu comme un cadre (forme « ${mot} » perdue)`)
      if (stereo || couleur) avertir(n, `stéréotype ou couleur non repris : ${[stereo, couleur].filter(Boolean).join(' ')}`)
      profondeur += 1
      return
    }
    // Relation : A --> B : libellé   (A et B : alias, [Composant], () Interface, "Nom")
    const rel = l.match(new RegExp(String.raw`^(${NOM})\s+([<o*#x]?)([-.]+)(left|right|up|down|l|r|u|d)?([-.]*)([>o*#x]?)\s+(${NOM})\s*(?::\s*(.*))?$`, 'i'))
    if (rel) {
      const [, a, tete1, trait1, sens, trait2, tete2, b, texteRel] = rel
      const pointille = (trait1 + trait2).includes('.')
      const longueur = Math.max(1, (trait1 + trait2).length - 1)
      if (sens) avertir(n, `indication de direction « ${sens} » non reprise`)
      let [src, dst] = [a, b]
      let fleche = tete2 === '>' || tete1 === '<'
      if (tete1 === '<' && tete2 !== '>') [src, dst] = [b, a]
      if ((tete1 && tete1 !== '<') || (tete2 && tete2 !== '>')) avertir(n, `extrémité « ${tete1}${tete2} » rendue comme une flèche simple`)
      const ida = noeud(src, pad)
      const idb = noeud(dst, pad)
      const corpsFleche = pointille ? '-.' + '.'.repeat(longueur - 1) + (fleche ? '->' : '-') : '-'.repeat(longueur + 1) + (fleche ? '>' : '-')
      corps.push(`${pad}${ida} ${corpsFleche}${texteRel ? `|"${texteRel.replace(/"/g, "'").replace(/\\n/g, ' ')}"|` : ''} ${idb}`)
      return
    }
    // Feuille : [Libellé] as A   /   database "Nom" as A   /   () "Nom" as I   /   [Libellé] #couleur
    const feuille = l.match(new RegExp(String.raw`^(?:(${Object.keys(FORMES).join('|')})\s+)?(${NOM})(?:\s+as\s+([\w.]+))?\s*(<<[^>]+>>)?\s*(#\S+)?$`, 'i'))
    if (feuille) {
      const [, mot, nom, al, stereo, couleur] = feuille
      const forme = FORMES[(mot ?? (/^\(\)/.test(nom) ? 'interface' : 'component')).toLowerCase()]
      const id = identifiant(al ?? nom)
      alias.set(nom.trim(), id)
      if (al) alias.set(al, id)
      if (!declares.has(id)) { declares.add(id); corps.push(pad + forme(id, libelle(nom))) }
      if (stereo || couleur) avertir(n, `stéréotype ou couleur non repris : ${[stereo, couleur].filter(Boolean).join(' ')}`)
      return
    }
    avertir(n, `construction non reconnue : « ${l} »`)
  })
  return { mermaid: [`flowchart ${direction}`, ...corps].join('\n'), avertissements }
}
