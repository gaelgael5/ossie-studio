import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import { OSSIE_COLORS } from '../colorStyle'
import { BusyButton } from '../components/BusyButton'
import { ColorStylePreview } from '../components/ColorStylePreview'
import { ErrorList } from '../components/ErrorList'
import { errorMessages } from '../errors'
import { useFieldEdit } from '../formEdits'
import { SPACE_ME_KEY } from '../spaceCapabilities'

// Le style de couleur d'un espace (Gael, 28/12/2026) : son administrateur en choisit un
// parmi ceux des Réglages, et toutes les personnes de l'espace le voient. La section
// n'apparaît qu'avec `spaces:admin` sur l'espace, que le serveur redemande à chaque appel.
export function SpaceColorStyleSection({ spaceId }: { spaceId: string }) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const me = useQuery({ queryKey: [SPACE_ME_KEY, spaceId], queryFn: () => api.mySpaceCapabilities(spaceId) })
  const canAdminister = (me.data?.capabilities ?? []).includes('spaces:admin')
  const choice = useQuery({
    queryKey: ['space-color-style', spaceId],
    queryFn: () => api.getSpaceColorStyle(spaceId),
    enabled: canAdminister,
  })
  const field = useFieldEdit<string | null>(choice.data?.style_id ?? null)
  const save = useMutation({
    mutationFn: async () => {
      const sent = field.sending()
      return { sent, data: await api.setSpaceColorStyle(spaceId, sent.value) }
    },
    onSuccess: async ({ sent, data }) => {
      queryClient.setQueryData(['space-color-style', spaceId], data)
      field.settle(sent)
      // La liste des espaces porte leur style : la relire met la page aux nouvelles couleurs.
      // Celle des réglages dit quels espaces portent chaque style.
      await Promise.all(
        ['spaces', 'color-styles'].map((key) => queryClient.invalidateQueries({ queryKey: [key] })),
      )
    },
  })

  if (!canAdminister) return null
  const error = choice.error ?? save.error
  const options = [
    { id: null, name: t('spaceColorStyleNone'), ...OSSIE_COLORS },
    ...(choice.data?.styles ?? []),
  ]
  return (
    <section className="page-section">
      <div className="section-head">
        <h2 className="section-title">{t('spaceColorStyleTitle')}</h2>
      </div>
      <p className="muted">{t('spaceColorStyleIntro')}</p>
      <ErrorList messages={error ? errorMessages(t, error) : []} />
      {choice.data ? (
        <form
          className="panel stack"
          onSubmit={(e) => {
            e.preventDefault()
            save.mutate()
          }}
        >
          <div className="color-style-grid" role="radiogroup" aria-label={t('spaceColorStyleTitle')}>
            {options.map((option) => (
              <label key={option.id ?? 'ossie'} className="color-style-option">
                <span className="row">
                  <input
                    type="radio"
                    name={`color-style-${spaceId}`}
                    checked={field.value === option.id}
                    disabled={save.isPending}
                    onChange={() => field.set(option.id)}
                  />
                  {option.name}
                </span>
                <ColorStylePreview colors={option} />
              </label>
            ))}
          </div>
          <div className="row">
            <BusyButton
              type="submit"
              className="btn btn-primary"
              disabled={!field.dirty}
              busy={save.isPending}
              busyText={t('colorStyleSaveBusy')}
            >
              {t('spaceColorStyleApply')}
            </BusyButton>
          </div>
        </form>
      ) : null}
    </section>
  )
}
