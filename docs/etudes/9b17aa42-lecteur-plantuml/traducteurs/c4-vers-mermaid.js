// Prototype de la piste « traduire » : C4-PlantUML → Mermaid C4 (étude 9b17aa42).
// Sert à COMPARER avec le moteur officiel ; ce n'est pas la piste recommandée.
// Fonction pure : texte PlantUML → { mermaid, avertissements }. Chaque ligne non reprise
// produit un avertissement (ligne, motif) : aucune perte silencieuse.

const ENTETES = {
  C4_Context: 'C4Context',
  C4_Container: 'C4Container',
  C4_Component: 'C4Component',
  C4_Dynamic: 'C4Dynamic',
  C4_Deployment: 'C4Deployment',
}

// Macros que Mermaid C4 connaît sous le même nom.
const ELEMENTS = new Set([
  'Person', 'Person_Ext', 'System', 'System_Ext', 'SystemDb', 'SystemDb_Ext', 'SystemQueue',
  'SystemQueue_Ext', 'Container', 'Container_Ext', 'ContainerDb', 'ContainerDb_Ext',
  'ContainerQueue', 'ContainerQueue_Ext', 'Component', 'Component_Ext', 'ComponentDb',
  'ComponentDb_Ext', 'ComponentQueue', 'ComponentQueue_Ext',
])
const FRONTIERES = new Set([
  'Boundary', 'Enterprise_Boundary', 'System_Boundary', 'Container_Boundary', 'Node',
  'Node_L', 'Node_R', 'Deployment_Node', 'Deployment_Node_L', 'Deployment_Node_R',
])
const RELATIONS = new Set([
  'Rel', 'BiRel', 'Rel_U', 'Rel_Up', 'Rel_D', 'Rel_Down', 'Rel_L', 'Rel_Left', 'Rel_R',
  'Rel_Right', 'Rel_Back', 'RelIndex',
])
// Relations sans équivalent Mermaid : remplacées, avec avertissement.
const RELATIONS_APPROCHEES = {
  Rel_Neighbor: 'Rel',
  Rel_Back_Neighbor: 'Rel_Back',
  BiRel_Neighbor: 'BiRel',
}
// Macros de style ou de mise en page : ignorées (on affiche la structure).
const IGNOREES = /^(LAYOUT_\w+|SHOW_LEGEND|SHOW_FLOATING_LEGEND|HIDE_STEREOTYPE|SHOW_PERSON_\w+|HIDE_PERSON_SPRITE|AddElementTag|AddRelTag|AddBoundaryTag|AddPersonTag|AddSystemTag|AddContainerTag|AddComponentTag|AddNodeTag|UpdateElementStyle|UpdateRelStyle|UpdateBoundaryStyle|UpdateSkinparamsAndLegendEntry|SetDefaultLegendEntries|SetPropertyHeader|AddProperty|WithoutPropertyHeader)\s*\(/

/** Découpe les arguments d'un appel de macro (guillemets respectés). */
function argumentsDe(texte) {
  const args = []
  let cur = ''
  let entreGuillemets = false
  for (const ch of texte) {
    if (ch === '"') { entreGuillemets = !entreGuillemets; continue }
    if (ch === ',' && !entreGuillemets) { args.push(cur.trim()); cur = ''; continue }
    cur += ch
  }
  if (cur.trim() !== '' || args.length > 0) args.push(cur.trim())
  return args
}

function citer(v) {
  return '"' + v.replace(/"/g, "'").replace(/\\n/g, ' ') + '"'
}

/**
 * Traduit un diagramme C4-PlantUML en Mermaid C4.
 * @param {string} texte source PlantUML
 * @returns {{ mermaid: string, avertissements: {ligne: number, message: string}[] }}
 */
export function c4VersMermaid(texte) {
  const lignes = texte.split(/\r\n|\r|\n/)
  const avertissements = []
  const avertir = (ligne, message) => avertissements.push({ ligne, message })
  let entete = null
  const corps = []
  let profondeur = 0
  lignes.forEach((brute, i) => {
    const n = i + 1
    const l = brute.trim()
    if (l === '' || l.startsWith("'") || /^@(start|end)uml/.test(l)) return
    const inc = l.match(/^!include\w*\s+(.+)$/)
    if (inc) {
      const nom = inc[1].match(/(C4_\w+?)(?:\.puml)?>?\s*$/)
      if (nom && ENTETES[nom[1]]) {
        entete = entete ?? ENTETES[nom[1]]
        avertir(n, `include non suivi : les macros ${nom[1]} sont connues du traducteur`)
      } else {
        avertir(n, `include non suivi : ${inc[1]}`)
      }
      return
    }
    const titre = l.match(/^title\s+(.+)$/)
    if (titre) { corps.push(`  title ${titre[1]}`); return }
    if (l === '}') {
      if (profondeur > 0) { profondeur -= 1; corps.push('  '.repeat(profondeur + 1) + '}') }
      return
    }
    if (IGNOREES.test(l)) {
      avertir(n, `non repris (style ou mise en page) : ${l.replace(/\(.*$/, '()')}`)
      return
    }
    const appel = l.match(/^(\w+)\s*\((.*)\)\s*(\{)?\s*$/)
    if (!appel) {
      avertir(n, `construction non reconnue : « ${l} »`)
      return
    }
    let [, macro, brut, accolade] = appel
    const args = argumentsDe(brut)
    // Paramètres nommés ($tags=…, $link=…, $sprite=…) : Mermaid n'en reprend que certains.
    const positionnels = args.filter((a) => !/^\$\w+\s*=/.test(a))
    const nommes = args.filter((a) => /^\$\w+\s*=/.test(a))
    if (nommes.length > 0) avertir(n, `paramètres nommés ignorés : ${nommes.map((a) => a.split('=')[0]).join(', ')}`)
    if (RELATIONS_APPROCHEES[macro]) {
      avertir(n, `${macro} sans équivalent Mermaid : remplacé par ${RELATIONS_APPROCHEES[macro]} (placement côte à côte perdu)`)
      macro = RELATIONS_APPROCHEES[macro]
    }
    const pad = '  '.repeat(profondeur + 1)
    if (ELEMENTS.has(macro) || RELATIONS.has(macro)) {
      corps.push(`${pad}${macro}(${positionnels.map((a, k) => (k === 0 || (RELATIONS.has(macro) && k === 1) ? a : citer(a))).join(', ')})`)
      return
    }
    if (FRONTIERES.has(macro)) {
      corps.push(`${pad}${macro}(${positionnels.map((a, k) => (k === 0 ? a : citer(a))).join(', ')}) {`)
      if (accolade) profondeur += 1
      return
    }
    avertir(n, `macro inconnue du traducteur : ${macro}`)
  })
  if (!entete) {
    entete = 'C4Context'
    avertir(0, 'niveau C4 inconnu (pas d\'include C4_…) : rendu en C4Context')
  }
  return { mermaid: [entete, ...corps].join('\n'), avertissements }
}
