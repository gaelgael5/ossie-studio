import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { CartoDmnObject } from '../apiClient'
import { ErrorList } from '../components/ErrorList'
import { DMN_CHANGE_EVENT, DMN_TAG, loadUrbanDmn } from './urbanDmn'
import type { DmnElement } from './urbanDmn'

// L'éditeur d'une décision (ticket 370d1409) : l'élément `<urban-dmn>`, qui reçoit le
// XML tel quel et les objets référencés avec leur nom à jour (il les applique). Son thème
// suit celui d'Ossie par le raccord `--urban-dmn-*` de styles.css. Le composant montre
// soit le schéma, soit la table d'une décision (pas les deux côte à côte) : `view` passe
// de l'un à l'autre. Sans le droit d'écrire, il s'ouvre en lecture seule (urban-dmn 0.1.1,
// ticket 9bdd5298) : on navigue, on ouvre la table, rien ne se modifie.

export type DecisionView = 'schema' | 'table'

interface Props {
  xml: string
  references: CartoDmnObject[]
  view: DecisionView
  /** Lecture seule : posée avant l'ajout de l'élément à la page (lue à sa création). */
  readOnly?: boolean
  /** À chaque modification du modèle (indicateur « modifié »). */
  onChanged?: () => void
  /** Une fois la décision ouverte : l'élément, pour la pose et l'enregistrement. */
  onReady?: (element: DmnElement) => void
}

export function DecisionEditor({ xml, references, view, readOnly = false, onChanged, onReady }: Props) {
  const { t } = useTranslation()
  const host = useRef<HTMLDivElement | null>(null)
  const element = useRef<DmnElement | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [opened, setOpened] = useState(0)
  // Les rappels changent à chaque rendu : on garde les derniers sans recréer l'élément.
  const latest = useRef({ references, onChanged, onReady })
  latest.current = { references, onChanged, onReady }

  useEffect(() => {
    let cancelled = false
    const container = host.current
    setError(null)
    loadUrbanDmn()
      .then(() => {
        if (cancelled || !container) return
        const created = document.createElement(DMN_TAG) as DmnElement
        created.readOnly = readOnly
        created.delegates = {
          resolveObjectName: (ref) => latest.current.references.find((r) => r.cle === ref.cle)?.nom,
        }
        created.addEventListener(DMN_CHANGE_EVENT, () => latest.current.onChanged?.())
        container.replaceChildren(created)
        created.setXml(xml, { referencedObjects: references })
        if (created.lastError) {
          setError(created.lastError)
          return
        }
        element.current = created
        setOpened((n) => n + 1)
        latest.current.onReady?.(created)
      })
      .catch((e: unknown) => {
        if (!cancelled) setError(e instanceof Error ? e.message : String(e))
      })
    return () => {
      cancelled = true
      element.current = null
      container?.replaceChildren()
    }
  }, [xml, references, readOnly])

  useEffect(() => {
    const current = element.current
    if (!current || opened === 0) return
    if (view === 'table') {
      current.openDecisionTable().catch((e: unknown) => setError(e instanceof Error ? e.message : String(e)))
    } else if (current.openedDecisionId !== undefined) {
      current.closeDecisionTable()
    }
  }, [view, opened])

  return (
    <>
      <ErrorList messages={error ? [t('cartoDecisionEditorError', { message: error })] : []} />
      <div ref={host} className="carto-decision-editor" aria-label={t('cartoDecisionEditor')} role="region" />
    </>
  )
}
