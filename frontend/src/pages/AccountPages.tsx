import { useState } from 'react'
import type { ReactNode } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { api } from '../apiClient'
import { errorMessages } from '../errors'
import { ErrorList } from '../components/ErrorList'

// Les écrans d'avant la connexion de l'epic « Inscription » : créer un compte et le
// confirmer (ticket e932a493), mot de passe oublié et nouveau mot de passe (ticket
// cdd479c6). Le serveur ne dit jamais si une adresse a un compte : les messages de
// réussite sont donc les mêmes dans tous les cas.

const MIN_PASSWORD = 12

function Card({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="login-stage">
      <main className="panel auth-card stack login-fade">
        <h1 className="page-title">{title}</h1>
        {children}
      </main>
    </div>
  )
}

function PasswordPair({
  password,
  confirm,
  onPassword,
  onConfirm,
}: {
  password: string
  confirm: string
  onPassword: (v: string) => void
  onConfirm: (v: string) => void
}) {
  const { t } = useTranslation()
  return (
    <>
      <div className="field">
        <label htmlFor="new-password" className="field-label">
          {t('accountPassword')}
        </label>
        <input
          id="new-password"
          type="password"
          className="input"
          autoComplete="new-password"
          value={password}
          onChange={(e) => onPassword(e.target.value)}
        />
        <span className="field-hint">{t('accountPasswordHint', { min: MIN_PASSWORD })}</span>
      </div>
      <div className="field">
        <label htmlFor="new-password-confirm" className="field-label">
          {t('accountPasswordConfirm')}
        </label>
        <input
          id="new-password-confirm"
          type="password"
          className="input"
          autoComplete="new-password"
          value={confirm}
          onChange={(e) => onConfirm(e.target.value)}
        />
      </div>
    </>
  )
}

/** Les problèmes vus avant l'envoi ; le serveur reste juge (longueur, adresse…). */
function passwordProblems(t: TFunction, password: string, confirm: string): string[] {
  if (password.length > 0 && password.length < MIN_PASSWORD) return [t('fields.password_too_short')]
  if (confirm && password !== confirm) return [t('accountPasswordMismatch')]
  return []
}

export function SignupPage() {
  const { t, i18n } = useTranslation()
  const options = useQuery({ queryKey: ['signup-options'], queryFn: api.getSignupOptions, retry: false })
  const [email, setEmail] = useState('')
  const [name, setName] = useState('')
  const [password, setPassword] = useState('')
  const [confirm, setConfirm] = useState('')
  const [shown, setShown] = useState<string[]>([])
  const send = useMutation({
    mutationFn: () => api.signup({ email: email.trim(), display_name: name.trim(), password, language: i18n.language.startsWith('en') ? 'en' : 'fr' }),
  })
  if (options.data && !options.data.inscription) {
    return (
      <Card title={t('signupPageTitle')}>
        <p>{t('errors.signup_disabled')}</p>
        <Link to="/login">{t('accountBackToLogin')}</Link>
      </Card>
    )
  }
  if (send.isSuccess) {
    return (
      <Card title={t('signupPageTitle')}>
        <p role="status">{t('signupMailSent', { email: email.trim() })}</p>
        <p className="muted small">{t('signupMailSentHint')}</p>
        <Link to="/login">{t('accountBackToLogin')}</Link>
      </Card>
    )
  }
  const problems = passwordProblems(t, password, confirm)
  const ready = email.trim() && name.trim() && password && confirm && problems.length === 0
  return (
    <Card title={t('signupPageTitle')}>
      <p className="muted">{t('signupPageIntro')}</p>
      <ErrorList messages={[...shown, ...(send.error ? errorMessages(t, send.error) : [])]} />
      <form
        className="stack"
        noValidate
        onSubmit={(e) => {
          e.preventDefault()
          setShown(problems)
          if (ready) send.mutate()
        }}
      >
        <div className="field">
          <label htmlFor="signup-email" className="field-label">
            {t('emailLabel')}
          </label>
          <input id="signup-email" type="email" className="input" autoComplete="email" autoFocus value={email} onChange={(e) => setEmail(e.target.value)} />
        </div>
        <div className="field">
          <label htmlFor="signup-name" className="field-label">
            {t('accountName')}
          </label>
          <input id="signup-name" className="input" autoComplete="name" value={name} onChange={(e) => setName(e.target.value)} />
        </div>
        <PasswordPair password={password} confirm={confirm} onPassword={setPassword} onConfirm={setConfirm} />
        {problems.length > 0 ? <p className="field-error">{problems[0]}</p> : null}
        <button type="submit" className="btn btn-primary btn-block" disabled={!ready || send.isPending}>
          {send.isPending ? t('accountSending') : t('signupSubmit')}
        </button>
      </form>
      <Link to="/login" className="small">
        {t('signupHaveAccount')}
      </Link>
    </Card>
  )
}

export function SignupConfirmPage() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [searchParams] = useSearchParams()
  const token = searchParams.get('jeton') ?? ''
  const confirm = useMutation({
    mutationFn: () => api.confirmSignup(token),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ['session'] })
      navigate('/', { replace: true })
    },
  })
  // La confirmation part au clic, jamais à l'ouverture de la page (Gael, 07/12/2026) : les
  // filtres de messagerie (liens fiables, antivirus) ouvrent chaque lien d'un mail, certains
  // en exécutant la page ; confirmé à l'ouverture, le lien était consommé par le robot, et
  // la personne trouvait un lien « plus valable » alors que son compte était créé.
  return (
    <Card title={t('signupConfirmTitle')}>
      {!token || confirm.isError ? (
        <>
          <ErrorList messages={confirm.error ? errorMessages(t, confirm.error) : [t('errors.signup_token_invalid')]} />
          {/* Lien déjà servi : souvent par un robot, le compte existe alors déjà. */}
          <p>{t('signupMaybeDone')}</p>
          <Link to="/login" className="btn btn-primary btn-block">
            {t('signupGoLogin')}
          </Link>
          <Link to="/inscription" className="small">
            {t('signupStartAgain')}
          </Link>
        </>
      ) : (
        <>
          <p>{t('signupConfirmIntro')}</p>
          <button
            type="button"
            className="btn btn-primary btn-block"
            disabled={confirm.isPending}
            onClick={() => confirm.mutate()}
          >
            {confirm.isPending ? t('signupConfirming') : t('signupConfirmButton')}
          </button>
        </>
      )}
    </Card>
  )
}

export function ForgotPasswordPage() {
  const { t } = useTranslation()
  const [searchParams] = useSearchParams()
  const options = useQuery({ queryKey: ['signup-options'], queryFn: api.getSignupOptions, retry: false })
  const [email, setEmail] = useState(searchParams.get('email') ?? '')
  const send = useMutation({ mutationFn: () => api.forgotPassword(email.trim()) })
  if (options.data && !options.data.mot_de_passe_oublie) {
    return (
      <Card title={t('forgotTitle')}>
        <p>{t('errors.signup_disabled')}</p>
        <Link to="/login">{t('accountBackToLogin')}</Link>
      </Card>
    )
  }
  if (send.isSuccess) {
    return (
      <Card title={t('forgotTitle')}>
        <p role="status">{t('forgotSent')}</p>
        <Link to="/login">{t('accountBackToLogin')}</Link>
      </Card>
    )
  }
  return (
    <Card title={t('forgotTitle')}>
      <p className="muted">{t('forgotIntro')}</p>
      <ErrorList messages={send.error ? errorMessages(t, send.error) : []} />
      <form
        className="stack"
        noValidate
        onSubmit={(e) => {
          e.preventDefault()
          if (email.trim()) send.mutate()
        }}
      >
        <div className="field">
          <label htmlFor="forgot-email" className="field-label">
            {t('emailLabel')}
          </label>
          <input id="forgot-email" type="email" className="input" autoComplete="email" autoFocus value={email} onChange={(e) => setEmail(e.target.value)} />
        </div>
        <button type="submit" className="btn btn-primary btn-block" disabled={!email.trim() || send.isPending}>
          {send.isPending ? t('accountSending') : t('forgotSubmit')}
        </button>
      </form>
      <Link to="/login" className="small">
        {t('accountBackToLogin')}
      </Link>
    </Card>
  )
}

export function ResetPasswordPage() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const [searchParams] = useSearchParams()
  const token = searchParams.get('jeton') ?? ''
  const valid = useQuery({
    queryKey: ['reset-token', token],
    queryFn: () => api.checkResetToken(token),
    enabled: Boolean(token),
    retry: false,
  })
  const [password, setPassword] = useState('')
  const [confirm, setConfirm] = useState('')
  const save = useMutation({
    mutationFn: () => api.resetPassword(token, password),
    onSuccess: () => navigate('/login?reinitialise=1', { replace: true }),
  })
  if (!token || valid.data?.valid === false) {
    return (
      <Card title={t('resetTitle')}>
        <ErrorList messages={[t('errors.signup_token_invalid')]} />
        <Link to="/mot-de-passe/oublie">{t('resetAskAgain')}</Link>
      </Card>
    )
  }
  const problems = passwordProblems(t, password, confirm)
  const ready = password && confirm && problems.length === 0
  return (
    <Card title={t('resetTitle')}>
      <p className="muted">{t('resetIntro')}</p>
      <ErrorList messages={save.error ? errorMessages(t, save.error) : []} />
      <form
        className="stack"
        noValidate
        onSubmit={(e) => {
          e.preventDefault()
          if (ready) save.mutate()
        }}
      >
        <PasswordPair password={password} confirm={confirm} onPassword={setPassword} onConfirm={setConfirm} />
        {problems.length > 0 ? <p className="field-error">{problems[0]}</p> : null}
        <button type="submit" className="btn btn-primary btn-block" disabled={!ready || save.isPending || !valid.data}>
          {save.isPending ? t('accountSending') : t('resetSubmit')}
        </button>
      </form>
      {save.isError ? <Link to="/mot-de-passe/oublie">{t('resetAskAgain')}</Link> : null}
    </Card>
  )
}
