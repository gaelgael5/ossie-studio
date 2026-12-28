import { useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { EditsChangedElsewhere } from '../components/EditsChangedElsewhere'
import { sameFormValue, useFormEdits } from '../formEdits'
import { useUnsaved } from '../referentiels/unsaved'

// Définition propre au type (ticket 46a0d9b1, Gael : « je veux pouvoir personnaliser le
// message dans le paramétrage de la relation »). Les fenêtres « Relier » la montrent sous
// le type à la place de celle du concept ArchiMate, rappelée ici en exemple. Enregistrée
// par son propre bouton (fichier d'extension du type), comme les étiquettes.
//
// La saisie est gardée à part de la lecture (`useFormEdits`, cause B du ticket a4bc300a) :
// une relecture du type ne la remplace plus ; si la définition a changé ailleurs pendant
// qu'on la modifie, l'avis de la page d'un type le dit.

const MAX = 500

/** Préfixe des sections de la page d'un type enregistrées par leur propre bouton (définition,
 *  étiquettes, présentations, vues) dans la garde de sortie : quitter l'onglet qui les montre
 *  les démonte, la page le demande d'abord. */
export const TYPE_SECTION_PREFIX = 'type-section:'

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
  const read = useMemo(() => ({ text: saved }), [saved])
  const form = useFormEdits(read)
  const text = form.values.text
  const dirty = text.trim() !== saved
  const save = useMutation({
    mutationFn: async () => {
      const sent = form.sending()
      await api.saveCartoTypeDefinition(spaceId, branchId, slug, (sent.text ?? saved).trim())
      return sent
    },
    onSuccess: async (sent) => {
      // Les fenêtres « Relier » (diagramme, fiche) relisent les types permis.
      await Promise.all(
        [['carto-type'], ['carto-model-connect'], ['carto-relation-types'], ['draft'], ['draftChanges']].map((queryKey) =>
          queryClient.invalidateQueries({ queryKey }),
        ),
      )
      form.settle(sent)
    },
  })
  // Comparées sans les espaces autour, comme à l'enregistrement : la relecture de ce qu'on
  // vient d'envoyer ne passe pas pour une écriture faite ailleurs.
  const changedElsewhere = form.edited('text') && !sameFormValue(form.base('text').trim(), saved.trim())
  // Garde de sortie (ticket 2 de l'epic « Ne jamais perdre une saisie ») : la page d'un type
  // demande avant de quitter une saisie non enregistrée de cette section.
  useUnsaved(
    `${TYPE_SECTION_PREFIX}definition`,
    { label: t('cartoDefinitionTitle'), dirty: !readOnly && dirty, saveable: true },
    () => save.mutateAsync(),
    form.discard,
  )
  return (
    <section className="panel stack carto-labels" aria-label={t('cartoDefinitionTitle')}>
      <div className="carto-detail-title">{t('cartoDefinitionTitle')}</div>
      <p className="muted small">{t('cartoDefinitionHint')}</p>
      <EditsChangedElsewhere
        show={changedElsewhere && !readOnly && !save.isPending}
        message={t('cartoTypeChangedElsewhere')}
        onReload={form.discard}
      />
      <textarea
        className="input"
        rows={2}
        maxLength={MAX}
        aria-label={t('cartoDefinitionTitle')}
        placeholder={archimateDefinition}
        value={text}
        disabled={readOnly}
        onChange={(e) => form.set('text', e.target.value)}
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
            <button type="button" className="btn btn-sm" onClick={form.discard}>
              {t('cancel')}
            </button>
          ) : null}
        </div>
      ) : null}
    </section>
  )
}
