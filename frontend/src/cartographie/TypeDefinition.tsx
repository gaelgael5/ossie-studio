import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'

// Définition propre au type (ticket 46a0d9b1, Gael : « je veux pouvoir personnaliser le
// message dans le paramétrage de la relation »). Les fenêtres « Relier » la montrent sous
// le type à la place de celle du concept ArchiMate, rappelée ici en exemple. Enregistrée
// par son propre bouton (fichier d'extension du type), comme les étiquettes.

const MAX = 500

export function TypeDefinition({
  spaceId,
  branchId,
  slug,
  saved,
  archimateDefinition,
  readOnly,
}: {
  spaceId: string
  branchId: string
  slug: string
  saved: string
  /** La définition du concept ArchiMate, montrée quand le type n'a pas la sienne. */
  archimateDefinition: string
  readOnly: boolean
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [text, setText] = useState(saved)
  const [shown, setShown] = useState(saved)
  if (shown !== saved) {
    setShown(saved)
    setText(saved)
  }
  const dirty = text.trim() !== saved
  const save = useMutation({
    mutationFn: () => api.saveCartoTypeDefinition(spaceId, branchId, slug, text.trim()),
    onSuccess: async () => {
      // Les fenêtres « Relier » (diagramme, fiche) relisent les types permis.
      await Promise.all(
        [['carto-type'], ['carto-model-connect'], ['carto-relation-types'], ['draft'], ['draftChanges']].map((queryKey) =>
          queryClient.invalidateQueries({ queryKey }),
        ),
      )
    },
  })
  return (
    <section className="panel stack carto-labels" aria-label={t('cartoDefinitionTitle')}>
      <div className="carto-detail-title">{t('cartoDefinitionTitle')}</div>
      <p className="muted small">{t('cartoDefinitionHint')}</p>
      <textarea
        className="input"
        rows={2}
        maxLength={MAX}
        aria-label={t('cartoDefinitionTitle')}
        placeholder={archimateDefinition}
        value={text}
        disabled={readOnly}
        onChange={(e) => setText(e.target.value)}
      />
      {!text.trim() && archimateDefinition ? (
        <p className="muted small">{t('cartoDefinitionArchimate', { text: archimateDefinition })}</p>
      ) : null}
      <ErrorList messages={save.error ? errorMessages(t, save.error) : []} />
      {!readOnly ? (
        <div className="row">
          <BusyButton
            type="button"
            className="btn btn-primary btn-sm"
            busy={save.isPending}
            busyText={t('cartoLabelsSaveBusy')}
            disabled={!dirty}
            onClick={() => save.mutate()}
          >
            {t('cartoDefinitionSave')}
          </BusyButton>
          {dirty ? (
            <button type="button" className="btn btn-sm" onClick={() => setText(saved)}>
              {t('cancel')}
            </button>
          ) : null}
        </div>
      ) : null}
    </section>
  )
}
