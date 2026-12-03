// Prototype du lecteur PlantUML recommandé (étude 9b17aa42) : le moteur officiel
// @plantuml/core (PlantUML compilé en JavaScript par TeaVM, licence MIT) tourne dans le
// navigateur. Aucun diagramme ne quitte la page : pas de serveur de rendu, pas de CDN.
//
// Ce fichier préfigure ce que porterait le composant <urban-plantuml> :
//  1. préparer le texte : les include d'URL connus deviennent la bibliothèque embarquée,
//     les autres sont neutralisés, avec un avertissement chacun ;
//  2. charger le moteur et les bibliothèques depuis les fichiers locaux, par une liste
//     blanche (PLANTUML_STDLIB_LOADER) ;
//  3. rendre, reconnaître une image d'erreur de PlantUML (et réessayer sans formes SDL
//     pour une activité refusée), nettoyer le SVG ;
//  4. rendre compte : SVG + avertissements, ou erreur + texte source.

/** Bibliothèques standard embarquées : nom du paquet → version (affichée dans les avertissements). */
export const BIBLIOTHEQUES = { c4: 'C4-PlantUML 2.13.0', archimate: 'Archimate-PlantUML 3.2.2' }

// Include d'URL qu'on sait remplacer par la bibliothèque embarquée.
const URLS_CONNUES = [
  {
    motif: /^https?:\/\/raw\.githubusercontent\.com\/(?:plantuml-stdlib|RicardoNiepel)\/C4-PlantUML\/[^/]+\/(C4(?:_\w+)?)\.puml$/i,
    vers: (m) => `<C4/${m[1]}>`,
    lib: 'c4',
  },
  {
    motif: /^https?:\/\/raw\.githubusercontent\.com\/(?:plantuml-stdlib|ebbypeter)\/Archimate-PlantUML\/[^/]+\/Archimate\.puml$/i,
    vers: () => '<archimate/Archimate>',
    lib: 'archimate',
  },
]

const INCLUDE = /^(\s*)!(include(?:_many|_once|url|sub)?|import)\s+(.+?)\s*$/i
const THEME_DISTANT = /^(\s*)!theme\s+\S+\s+from\s+https?:\/\//i
// `!define NOM https://…` ou `!$nom = "https://…"` : un include qui commence par NOM vise une URL.
const DEFINE_URL = /^\s*!(?:define\s+(\w+)\s+|\$?(\w+)\s*\??=\s*"?)(https?:\/\/[^"\s]+)/i

/**
 * Prépare le texte pour un rendu sans réseau.
 * @param {string} texte
 * @returns {{ texte: string, avertissements: {ligne: number, message: string}[] }}
 */
export function preparer(texte) {
  const avertissements = []
  const prefixesUrl = new Map()
  const lignes = texte.split(/\r\n|\r|\n/).map((ligne, i) => {
    const n = i + 1
    const def = ligne.match(DEFINE_URL)
    if (def) prefixesUrl.set(def[1] ?? def[2], def[3])
    if (THEME_DISTANT.test(ligne)) {
      avertissements.push({ ligne: n, message: 'thème distant non chargé (aucun appel réseau) : thème par défaut' })
      return `' [lecteur] ${ligne.trim()}`
    }
    const m = ligne.match(INCLUDE)
    if (!m) return ligne
    const [, indent] = m
    let cible = m[3]
    const tete = cible.match(/^\$?(\w+)(.*)$/)
    if (tete && prefixesUrl.has(tete[1])) cible = prefixesUrl.get(tete[1]) + tete[2]
    if (/^https?:/i.test(cible)) {
      for (const u of URLS_CONNUES) {
        const mm = cible.match(u.motif)
        if (mm) {
          const local = u.vers(mm)
          avertissements.push({ ligne: n, message: `include d'URL remplacé par la bibliothèque embarquée ${local} (${BIBLIOTHEQUES[u.lib]}) : le rendu peut différer si le dépôt visait une autre version` })
          return `${indent}!include ${local}`
        }
      }
      avertissements.push({ ligne: n, message: `include d'URL non suivi (aucun appel réseau) : ${cible}` })
      return `' [lecteur] ${ligne.trim()}`
    }
    const lib = cible.match(/^<([^/>]+)\//)
    if (lib && !BIBLIOTHEQUES[lib[1].toLowerCase()]) {
      avertissements.push({ ligne: n, message: `bibliothèque « ${lib[1]} » non embarquée : le diagramme ne peut pas être rendu tel quel` })
    } else if (!lib) {
      // Dans Ossie : fourni par l'hôte (fichier de la même source Git, dans raw).
      avertissements.push({ ligne: n, message: `include local « ${cible} » : fourni par l'hôte s'il le connaît, sinon non rendu` })
    }
    return ligne
  })
  return { texte: lignes.join('\n'), avertissements }
}

let moteur = null

/**
 * Charge le moteur une seule fois. `base` : dossier des fichiers de @plantuml/core ;
 * `stdlib` : dossier des bibliothèques embarquées (<nom>.min.js). Tout est local.
 */
export function chargerMoteur({ base, stdlib }) {
  if (moteur) return moteur
  window.PLANTUML_STDLIB_LOADER = (url, ok, err) => {
    let cible = null
    if (/^(themes|emoji|openiconic)\.js$/.test(url)) cible = base + url
    else {
      const lib = url.match(/^([\w-]+)\.min\.js$/)
      if (lib && BIBLIOTHEQUES[lib[1]]) cible = stdlib + url
    }
    if (!cible) { err(`non embarqué : ${url}`); return }
    const s = document.createElement('script')
    s.src = cible
    s.onload = () => ok()
    s.onerror = () => err(`échec du chargement local : ${cible}`)
    document.head.appendChild(s)
  }
  moteur = (async () => {
    // viz-global.js (Graphviz compilé) : script classique qui définit window.Viz.
    await new Promise((ok, ko) => {
      const s = document.createElement('script')
      s.src = base + 'viz-global.js'
      s.onload = ok
      s.onerror = () => ko(new Error('viz-global.js introuvable'))
      document.head.appendChild(s)
    })
    return import(/* @vite-ignore */ new URL(base + 'plantuml.js', document.baseURI).href)
  })()
  return moteur
}

// Marques d'une image d'erreur produite par PlantUML (le moteur rend l'erreur en SVG).
const ERREUR_PLANTUML = /^PlantUML version|Syntax Error\?|cannot include|Diagram not supported by this release|Cannot load theme/

/** Message court tiré de l'image d'erreur de PlantUML (une ligne de texte par <text>). */
function messageErreur(texte, svg) {
  const ligne = texte.match(/\(line (\d+)\)/)
  const ou = ligne ? `, ligne ${ligne[1]}` : ''
  const inc = texte.match(/cannot include (\S+)/i)
  if (inc) return `include impossible${ou} : ${inc[1]}`
  const genre = texte.match(/directive (@start\w+) is not recognized/)
  if (genre) return `genre non reconnu par cette version du moteur : ${genre[1]}`
  if (/Cannot load theme/.test(texte)) return `thème introuvable${ou}`
  // Erreur de syntaxe : la ligne « <motif> (Assumed diagram type: <genre>) ».
  const lignes = [...new DOMParser().parseFromString(svg, 'image/svg+xml').querySelectorAll('text')].map((t) => t.textContent || '')
  const motif = lignes.find((l) => /Assumed diagram type|Syntax Error/.test(l))
  if (motif) {
    const m = motif.match(/^(.*?)\s*\(Assumed diagram type: (\w+)\)/)
    const quoi = m ? m[1].replace('Syntax Error?', 'erreur de syntaxe') : motif
    return `PlantUML refuse ce texte${ou} : ${quoi}${m ? ` (genre supposé : ${m[2]})` : ''}`
  }
  return texte.replace(/^PlantUML version.*?\]\s*/, '').slice(0, 200)
}

// Formes SDL (`:texte|`, `:texte<`, `:texte>`) : la version 1.2026.10 du moteur les refuse
// dans une branche if ou une boucle (constaté sur deux diagrammes d'activité réels). En cas de
// refus, on réessaie en les dessinant comme des actions simples, avec un avertissement.
const FORME_SDL = /^(\s*(?:#\w+)?:.*?)[|<>]\s*$/
const FIN_BALISE = /<[^<>]*>\s*$/ // `:texte <color red>rouge</color>` : début d'une action sur plusieurs lignes

function sansFormesSdl(texte) {
  let n = 0
  const lignes = texte.split('\n').map((l) => {
    if ((FORME_SDL.test(l) && !FIN_BALISE.test(l)) || /^\s*>\s*$/.test(l)) {
      n += 1
      return l.replace(/[|<>]\s*$/, ';')
    }
    return l
  })
  return { texte: lignes.join('\n'), n }
}

/** Nettoyage minimal du SVG (Ossie utilisera DOMPurify, déjà présent via mermaid). */
function nettoyer(svg, avertissements) {
  const doc = new DOMParser().parseFromString(svg, 'image/svg+xml')
  doc.querySelectorAll('script, foreignObject').forEach((e) => e.remove())
  let images = 0
  doc.querySelectorAll('*').forEach((e) => {
    for (const a of [...e.attributes]) {
      if (/^on/i.test(a.name)) e.removeAttribute(a.name)
      if (/href$/i.test(a.name) && /^\s*javascript:/i.test(a.value)) e.removeAttribute(a.name)
    }
    if (e.tagName.toLowerCase() === 'image') {
      const href = e.getAttribute('href') || e.getAttribute('xlink:href') || ''
      if (/^https?:/i.test(href)) { e.remove(); images += 1 }
    }
    if (e.tagName.toLowerCase() === 'a') { e.setAttribute('target', '_blank'); e.setAttribute('rel', 'noopener noreferrer') }
  })
  if (images) avertissements.push({ ligne: 0, message: `${images} image(s) distante(s) retirée(s) du dessin` })
  return new XMLSerializer().serializeToString(doc.documentElement)
}

/**
 * Lit un diagramme PlantUML : { svg, avertissements } ou { erreur, avertissements }.
 * @param {string} texte source PlantUML (un bloc @start…@end)
 * @param {{ base: string, stdlib: string }} chemins
 */
export async function lire(texte, chemins) {
  const { texte: prepare, avertissements } = preparer(texte)
  const mod = await chargerMoteur(chemins)
  const t0 = performance.now()
  let r = await rendre(mod, prepare)
  if (r.textePlat && /Assumed diagram type: activity/.test(r.textePlat)) {
    const sdl = sansFormesSdl(prepare)
    if (sdl.n) {
      const r2 = await rendre(mod, sdl.texte)
      if (r2.svg && !r2.textePlat) {
        avertissements.push({ ligne: 0, message: `${sdl.n} forme(s) SDL (:texte|, :texte<, :texte>) dessinée(s) comme des actions simples : cette version du moteur les refuse dans un if ou une boucle` })
        r = r2
      }
    }
  }
  const ms = Math.round(performance.now() - t0)
  if (r.err !== undefined) {
    const genre = /Unsupported diagram type/.test(String(r.err)) ? 'genre non pris en charge par le moteur' : String(r.err)
    return { erreur: genre, avertissements, ms }
  }
  if (r.textePlat) {
    // PlantUML a dessiné son message d'erreur : on en tire un message court, l'hôte
    // affiche à côté le texte source.
    return { erreur: messageErreur(r.textePlat, r.svg), svgErreur: nettoyer(r.svg, avertissements), avertissements, ms }
  }
  return { svg: nettoyer(r.svg, avertissements), avertissements, ms }
}

/** Un rendu : { svg } ; { svg, textePlat } si c'est une image d'erreur de PlantUML ; ou { err }. */
async function rendre(mod, texte) {
  const r = await new Promise((ok) => mod.renderToString(texte.split('\n'), (svg) => ok({ svg }), (err) => ok({ err })))
  if (r.err !== undefined) return r
  const textePlat = (new DOMParser().parseFromString(r.svg, 'image/svg+xml').documentElement.textContent || '').trim()
  return ERREUR_PLANTUML.test(textePlat) ? { svg: r.svg, textePlat } : { svg: r.svg }
}
