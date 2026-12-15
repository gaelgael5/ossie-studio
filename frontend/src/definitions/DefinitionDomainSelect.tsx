import { useTranslation } from 'react-i18next'
import type { DefinitionDomainOption } from '../apiClient'

// Le domaine d'une définition (ticket 16148981) : un domaine de la cartographie, choisi
// dans une liste ; les domaines se créent dans la Cartographie, jamais ici. `unknown` : la
// valeur que le fichier porte déjà sans désigner aucun domaine (écrite avant ce ticket) ;
// elle reste proposée pour être gardée, avec la mention « absent de la cartographie ».
export function DefinitionDomainSelect({
  value,
  onChange,
  options,
  unknown,
}: {
  value: string
  onChange: (value: string) => void
  options: DefinitionDomainOption[]
  unknown: string
}) {
  const { t } = useTranslation()
  return (
    <select id="definition-domain" className="select" value={value} onChange={(e) => onChange(e.target.value)}>
      <option value="">{t('definitionDomainNone')}</option>
      {options.map((d) => (
        <option key={d.slug} value={d.slug}>
          {d.label}
        </option>
      ))}
      {unknown ? <option value={unknown}>{t('definitionDomainUnknown', { domain: unknown })}</option> : null}
    </select>
  )
}
