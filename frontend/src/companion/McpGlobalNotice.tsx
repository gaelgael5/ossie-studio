import { useEffect, useRef } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { companionMcpApi } from '../apiClient'
import { MY_MCP_KEY } from './McpAccess'

// Ticket 21ea221f, écueil « accès global expiré ou révoqué » : le MCP n'est plus branché
// pour ceux qui l'utilisent, et le volet le dit, sans casser la session. L'état vient du
// serveur (`/api/me/companion-mcp`, la dernière vérification de l'accès global faite à
// l'ouverture d'une session) : ce composant ne décide rien, il ne fait que montrer.
//
// Un avis à part plutôt qu'un événement de la session : le choix de l'accès est fait à
// l'ouverture, au même endroit pour tous les moteurs, et cet avis vaut pour chacun d'eux.

export function McpGlobalNotice({ busy }: { busy: boolean }) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const mine = useQuery({ queryKey: MY_MCP_KEY, queryFn: companionMcpApi.mine })
  // La vérification est faite à l'ouverture de la session, donc pendant le premier tour :
  // lu seulement à l'ouverture du volet, l'état serait celui d'avant, et l'avis se tairait
  // justement dans la session où l'accès vient d'être refusé. Relu à la fin de chaque tour.
  const wasBusy = useRef(busy)
  useEffect(() => {
    if (wasBusy.current && !busy) void queryClient.invalidateQueries({ queryKey: MY_MCP_KEY })
    wasBusy.current = busy
  }, [busy, queryClient])
  // Seuls les MCP allumés pour moi, pour lesquels l'accès global est celui que ma session
  // prend, et qu'il est indisponible : un accès individuel en ordre n'est pas concerné.
  const down = (mine.data?.catalog ?? []).filter(
    (entry) => entry.enabled && entry.uses === 'global' && entry.global?.state === 'unavailable',
  )
  if (down.length === 0) return null
  return (
    <p className="warn-note small" role="status">
      {t('companionMcpGlobalDown', { count: down.length, labels: down.map((entry) => entry.label).join(', ') })}
    </p>
  )
}
