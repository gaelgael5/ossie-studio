import { useEffect, useMemo, useRef } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'
import { api } from '../apiClient'
import { useSpaceCapabilities } from '../spaceCapabilities'
import { useWorkspace } from '../workspace'
import type { GlossaryHighlight } from './glossaryHighlight'
import { buildGlossary } from './glossaryMatch'
import { DEFINITIONS_QUERY, definitionPath } from './paths'

/** La personne lit-elle les définitions (`definitions:read`) DANS cet espace ? Faux tant que
 *  ses droits dans l'espace ne sont pas lus : le glossaire n'est alors pas demandé, au lieu
 *  de finir sur un 403 quand la lecture n'est gagnée que dans un autre espace. */
export function useCanReadDefinitions(spaceId: string | null): boolean {
  return useSpaceCapabilities(spaceId).can('definitions:read')
}

/** Tout le glossaire de la branche : une seule lecture, partagée par les fiches, les
 *  réglages et les textes affichés (tickets 0a62d480, 39a9960d). */
export function useGlossaryList(spaceId: string | null, branchId: string | null, enabled: boolean) {
  return useQuery({
    queryKey: [DEFINITIONS_QUERY, spaceId, branchId, 'glossary'],
    queryFn: () => api.listDefinitions(spaceId ?? '', branchId ?? ''),
    enabled: enabled && Boolean(spaceId && branchId),
  })
}

/** De quoi repérer les termes du glossaire dans un texte affiché en lecture (ticket
 *  39a9960d) ; null : rien à repérer — en édition (`active` faux), sans
 *  `definitions:read`, glossaire vide ou pas encore lu. */
export function useGlossaryHighlight(active: boolean): GlossaryHighlight | null {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const { spaceId, branchId } = useWorkspace()
  const allowed = useCanReadDefinitions(spaceId)
  const list = useGlossaryList(spaceId, branchId, active && allowed)
  const definitions = active && allowed ? list.data?.definitions : undefined
  // La navigation la plus récente, sans recalculer les repérages à chaque page.
  const go = useRef(navigate)
  useEffect(() => {
    go.current = navigate
  }, [navigate])
  return useMemo(() => {
    if (!definitions) return null
    const glossary = buildGlossary(
      // Les pluriels et les termes des cultures viennent du serveur (tickets 071aa423 et
      // 85b7abe2) : l'écran ne les calcule pas.
      definitions.map((d) => ({
        key: d.key,
        term: d.term,
        synonyms: d.synonyms,
        plurals: d.plurals,
        cultureNames: d.culture_names,
        excerpt: d.excerpt,
      })),
    )
    if (!glossary) return null
    const tip = (entry: { term: string; excerpt: string }) =>
      entry.excerpt ? t('glossaryTermTip', { term: entry.term, excerpt: entry.excerpt }) : entry.term
    return {
      glossary,
      href: definitionPath,
      tip,
      label: (text, entry) => t('glossaryTermLabel', { text, tip: tip(entry) }),
      open: (key) => go.current(definitionPath(key)),
    }
  }, [definitions, t])
}
