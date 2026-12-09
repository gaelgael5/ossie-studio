import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { CartoBpmnObject } from '../apiClient'
import { DiagramFrame } from '../components/DiagramFrame'
import { ErrorList } from '../components/ErrorList'
import type { DiagramNavigator, RelatedNames } from '../diagramNavigator'
import { BPMN_TAG, bpmnLinkedSearch, bpmnNavigator, bpmnObjectName, loadUrbanBpmn } from './urbanBpmn'
import type { BpmnDelegates, BpmnElement } from './urbanBpmn'

// L'éditeur d'un processus (ticket 48335b93) : l'élément `<urban-bpmn>`, qui reçoit le
// XML tel quel et les objets référencés avec leur nom à jour (il les applique), et les
// délégués d'Ossie (boîte à outils, pose, action d'un avertissement, rattacher un
// élément). Son thème suit celui d'Ossie par le raccord `urban-bpmn { --ub-* }` de
// styles.css. En lecture seule : on explore, on ne modifie pas.
// Recherche d'un objet (Ctrl/Commande + F) et recadrage : `DiagramFrame`, commun à tous les
// diagrammes. La recherche est confiée à Ossie (délégué `search`, urban-bpmn 0.4.0) : un
// élément rattaché est aussi trouvé par le nom de son objet dans la cartographie
// (`bpmnLinkedSearch`), même renommé dans le dessin, et par le nom des objets que la
// cartographie relie à cet objet (`related`). Un flux sans nom s'y lit « source → cible ».

interface Props {
  xml: string
  references: CartoBpmnObject[]
  delegates: BpmnDelegates
  readOnly: boolean
  /** À chaque modification du dessin (indicateur « modifié »). */
  onChanged?: () => void
  /** Une fois le processus chargé : l'élément, pour l'enregistrement. */
  onReady?: (element: BpmnElement) => void
  /** De quoi lire les objets que la cartographie relie à ceux du diagramme : la recherche
   *  les trouve aussi par leur nom (`useRelatedNames`). Absent : pas de recherche par là. */
  related?: RelatedNames
}

export function ProcessEditor({ xml, references, delegates, readOnly, onChanged, onReady, related }: Props) {
  const { t } = useTranslation()
  const host = useRef<HTMLDivElement | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [navigator, setNavigator] = useState<DiagramNavigator | null>(null)
  // Les rappels changent à chaque rendu : on garde les derniers sans recréer l'élément.
  const latest = useRef({ delegates, onChanged, onReady, related })
  latest.current = { delegates, onChanged, onReady, related }

  useEffect(() => {
    let cancelled = false
    const container = host.current
    setError(null)
    loadUrbanBpmn()
      .then(async () => {
        if (cancelled || !container) return
        const element = document.createElement(BPMN_TAG) as BpmnElement
        // Avant l'ajout au document : le mode est lu à la création de l'éditeur.
        element.readOnly = readOnly
        // Le nom, dans la cartographie, des objets rattachés : ceux de l'ouverture, puis
        // ceux posés ou rattachés depuis (la clé d'un outil peut être `type/CLÉ`). Indexés
        // par `type/CLÉ` (ticket 933068ae : une clé n'est unique que dans son type).
        const names = new Map(references.map((r) => [`${r.type}/${r.cle}`, r.nom]))
        const linked = bpmnLinkedSearch(
          (ref) => bpmnObjectName(names, ref),
          (objects) => latest.current.related?.(objects) ?? Promise.resolve({}),
        )
        element.delegates = {
          toolbox: (context) => latest.current.delegates.toolbox?.(context) ?? Promise.resolve([]),
          drop: async (cle) => {
            const dropped = await latest.current.delegates.drop!(cle)
            names.set(cle.includes('/') ? cle : `${dropped.type ?? ''}/${cle}`, dropped.nom)
            for (const member of dropped.membres ?? []) names.set(`${member.type}/${member.cle}`, member.nom)
            return dropped
          },
          action: (cle, action) => latest.current.delegates.action?.(cle, action),
          attach: async (context) => {
            const chosen = (await latest.current.delegates.attach?.(context)) ?? null
            if (chosen) names.set(`${chosen.type}/${chosen.cle}`, chosen.nom)
            return chosen
          },
          search: linked.delegate,
        }
        element.addEventListener('changed', () => latest.current.onChanged?.())
        container.replaceChildren(element)
        await element.loadXml(xml, { references })
        if (cancelled) return
        setNavigator(bpmnNavigator(element, linked))
        latest.current.onReady?.(element)
      })
      .catch((e: unknown) => {
        if (!cancelled) setError(e instanceof Error ? e.message : String(e))
      })
    return () => {
      cancelled = true
      setNavigator(null)
      container?.replaceChildren()
    }
  }, [xml, references, readOnly])

  return (
    <>
      <ErrorList messages={error ? [t('cartoProcessEditorError', { message: error })] : []} />
      <DiagramFrame
        className="carto-process-editor"
        label={t('cartoProcessEditor')}
        hostRef={host}
        navigator={navigator}
      />
    </>
  )
}
