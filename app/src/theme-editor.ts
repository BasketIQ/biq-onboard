export interface ClubTheme {
  schemaVersion?: number;
  status: 'active' | 'draft' | 'rejected' | 'pending';
  source?: {
    kind: string;
    homepageUrl: string;
    extractedAt: string;
    confidence: number;
  };
  seed?: {
    brand: string;
    brandAlt: string | null;
    detectedFrom: string;
    variant?: string;
  };
  logo?: {
    url: string | null;
    onLight: string | null;
    onDark?: string | null;
    rightsConfirmedAt: string | null;
    status: 'awaiting_rights' | 'confirmed' | 'rejected';
  } | null;
  tokens?: {
    light: Record<string, string>;
    dark: Record<string, string>;
  };
  gate?: {
    passed: boolean;
    failures: Array<{
      error?: string;
      fg?: string;
      bg?: string;
      ratio?: number;
      required?: number;
      fgHex?: string;
      bgHex?: string;
    }>;
  };
  activation?: {
    themeStatus: string;
    reason: string;
  };
}

export interface ThemeJob {
  revision?: string;
  previousTheme?: ClubTheme | null;
  // Canonical states (B10) — the server has no "completed" vocabulary.
  status: 'pending' | 'running' | 'succeeded' | 'uncertain' |
    'rejected_not_a_club' | 'unsupported_source' | 'unreachable' |
    'failed' | 'reverted';
  sourceUrl: string;
  requestedAt: string;
  finishedAt: string | null;
  attempts: number;
  verdict?: {
    verdict: string;
    score: number;
  } | null;
}

export interface ThemeCopy {
  applyIdentity: string;
  checkBeforeApply: string;
  clubColours: string;
  clubColoursHelp: string;
  clubLogo: string;
  confirm: string;
  crestPreview: string;
  dark: string;
  generating: string;
  identityApplied: string;
  identityManagedByAdmin: string;
  light: string;
  loading: string;
  logoAlt: string;
  logoRightsConfirm: string;
  logoRightsConfirmed: string;
  logoRightsNeeded: string;
  moreContrast: string;
  myClubFallback: string;
  noLogoFound: string;
  pendingColourChanges: string;
  preparePreview: string;
  preparePreviewContrast: string;
  previewAdd: string;
  previewLatest: string;
  previewPlan: string;
  previewPrepare: string;
  previewSelection: string;
  primary: string;
  primaryColour: string;
  processTooSlow: string;
  processing: string;
  proposeIdentity: string;
  restorePreviousIdentity: string;
  secondary: string;
  secondaryColour: string;
  softer: string;
  updateLogo: string;
  uploadFile: string;
  useDefaultIdentity: string;
  visibleToMembers: string;
  visualIdentity: string;
  visualIdentityHelp: string;
  websitePlaceholder: string;
  yourClubFallback: string;
  yourProposal: string;
  themeJob: Record<string, {title:string;description:string;action?:string|null}>;
}
const escapeHtml = (s: string): string =>
  String(s || '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]!));


const ADMIN_ROLES = ['administrator', 'sports_director', 'super_administrator'];
export class ThemeEditor {
  constructor(
    private readonly _theme: ClubTheme | null,
    private readonly _themeJob: ThemeJob | null,
    private readonly _org: {role?:string|null;club?:{id:string;name?:string}|null}|null,
    private readonly oc: ThemeCopy,
    private readonly retry:string,
    private readonly _identityColours: Record<string,{brand:string;alt:string}>,
    private readonly _loading:boolean,
    private readonly _isStale:boolean,
    private readonly _error:string|null
  ) {}
  renderClubDetails(club: { id: string; name?: string; website?: string }): string {
    const website = this._themeJob?.sourceUrl || club.website || '';
    const theme = this._theme;
    const job = this._themeJob;
    // B14: themeJob state matrix
    const jobStatus = job?.status || '';
    const jobCopy = jobStatus ? this.oc.themeJob[jobStatus] ?? null : null;
    const isPolling = jobStatus === 'pending' || jobStatus === 'running';
    // F5: Allow retry when the job is in a terminal failed state OR when
    // the staleness timeout has fired (job stuck pending/running without
    // a terminal callback for > _staleThresholdMs).
    // Note: "uncertain" is excluded — when a theme was extracted (even with
    // low confidence), the admin can activate/deactivate it directly via the
    // activation toggle. No retry needed.
    const canRetry = jobStatus === 'failed' || jobStatus === 'unreachable' || jobStatus === 'rejected_not_a_club' || jobStatus === 'unsupported_source' || this._isStale;

    return `
      <section class="onboard-section identity-editor" data-theme-editor="1">
        <h2 class="onboard-section-title">${escapeHtml(club.name || this.oc.myClubFallback)}</h2>

        ${this._error ? `<div class="onboard-error">${escapeHtml(this._error)}</div>` : ''}

        <div class="onboard-card">
          <h3 class="onboard-card-title">${this.oc.visualIdentity}</h3>
          <p class="onboard-card-desc">${this.oc.visualIdentityHelp}</p>
          <div class="onboard-form-row">
            <input type="url" class="onboard-input" data-website-input value="${escapeHtml(website)}" placeholder="${this.oc.websitePlaceholder}" ${this._loading || (isPolling && !this._isStale) ? 'disabled' : ''} />
            <button class="onboard-btn onboard-btn-primary" data-generate-btn ${this._loading || (isPolling && !this._isStale) ? 'disabled' : ''}>
              ${isPolling && !this._isStale ? this.oc.processing : this._loading ? this.oc.generating : this.oc.proposeIdentity}
            </button>
          </div>
        </div>

        ${jobCopy && !(jobStatus === 'succeeded' && theme?.status !== 'active') && !(jobStatus === 'uncertain' && theme) ? `
          <div class="onboard-card onboard-theme-job-state" data-job-state="${jobStatus}">
            <h3 class="onboard-card-title">${escapeHtml(jobCopy.title)}</h3>
            <p class="onboard-card-desc">${escapeHtml(jobCopy.description)}</p>
            ${jobCopy.action && !isPolling ? `<p class="onboard-card-action">${escapeHtml(jobCopy.action)}</p>` : ''}
            ${isPolling && !this._isStale ? `<div class="onboard-loading">${this.oc.processing}</div>` : ''}
            ${isPolling && this._isStale ? `<div class="onboard-error">${this.oc.processTooSlow}</div>` : ''}
            ${canRetry ? `<button class="onboard-btn onboard-btn-primary" data-retry-btn ${this._loading ? 'disabled' : ''}>${this.retry}</button>` : ''}
          </div>
        ` : ''}

        ${this._loading && !theme && !jobCopy ? `<div class="onboard-loading">${this.oc.loading}</div>` : ''}

        ${ADMIN_ROLES.includes(this._org?.role || '') ? `${this.renderLogoSection(theme)}${this.renderIdentityEditor(club.id)}${theme ? this.renderActivationToggle(theme, isPolling) : ''}` : `<p class="onboard-card-desc">${this.oc.identityManagedByAdmin}</p>`}
      </section>`;
  }

  private renderIdentityEditor(clubId: string): string {
    const hex = (v: string | null | undefined, fallback: string) => /^#[0-9a-f]{6}$/i.test(v || '') ? v! : fallback;
    const colours = this._identityColours[clubId] || { brand: hex(this._theme?.seed?.brand, '#123456'), alt: hex(this._theme?.seed?.brandAlt, '#ffffff') };
    const previews = (['light', 'dark'] as const).map(mode => {
      const t = this._theme?.tokens?.[mode];
      const bg = mode === 'light' ? '#f4f6fa' : '#080d1a';
      const fg = mode === 'light' ? '#0d1735' : '#f4f6fb';
      const header = hex(t?.['--biq-color-surface-inverse'], '#0a153a');
      const text = hex(t?.['--biq-color-inverse-text'], '#ffffff');
      const tint = hex(t?.['--biq-color-brand-tint'], bg);
      const onTint = hex(t?.['--biq-color-on-brand-tint'], fg);
      const logo = mode === 'light' ? this._theme?.logo?.onLight : this._theme?.logo?.onDark || this._theme?.logo?.onLight;
      return `<div class="identity-preview" style="background:${bg};color:${fg}"><span>${mode === 'light' ? this.oc.light : this.oc.dark}</span><div class="identity-preview-header" style="background:${header};color:${text}">${logo ? `<img src="${escapeHtml(logo)}" alt="${this.oc.crestPreview}">` : ''}${escapeHtml(this._org?.club?.name || this.oc.yourClubFallback)}</div><p>${this.oc.previewPlan}</p><p class="identity-preview-selection" style="background:${tint};color:${onTint}">${this.oc.previewSelection}</p><button type="button" tabindex="-1" aria-disabled="true">${this.oc.previewAdd}</button></div>`;
    }).join('');
    return `<div class="onboard-card"><h3 class="onboard-card-title">${this.oc.clubColours}</h3><p class="onboard-card-desc">${this.oc.clubColoursHelp}</p><div class="identity-colours"><label>${this.oc.primary} <input aria-label="${this.oc.primaryColour}" type="color" data-identity-brand value="${colours.brand}"></label><label>${this.oc.secondary} <input aria-label="${this.oc.secondaryColour}" type="color" data-identity-alt value="${colours.alt}"></label></div><div class="identity-variants">${[['standard', this.oc.preparePreview], ['contrast', this.oc.moreContrast], ['soft', this.oc.softer]].map(([id, label]) => `<button class="onboard-btn ${id === 'standard' ? 'onboard-btn-primary' : 'onboard-btn-secondary'}" data-identity-variant="${id}" ${this._loading ? 'disabled' : ''}>${label}</button>`).join('')}</div><p class="onboard-card-desc" role="status">${this._theme?.tokens ? this.oc.previewLatest : this.oc.previewPrepare}</p><div class="identity-previews">${previews}</div></div>`;
  }

  private renderActivationToggle(theme: ClubTheme, isPolling: boolean = false): string {
    const active = theme.status === 'active';
    const edited = this._identityColours[this._org?.club?.id || ''];
    const dirty = edited && (edited.brand.toLowerCase() !== theme.seed?.brand?.toLowerCase() || edited.alt.toLowerCase() !== theme.seed?.brandAlt?.toLowerCase());
    const ready = (!theme.logo?.onLight || !!theme.logo.rightsConfirmedAt) && theme.gate?.passed === true && !isPolling && !this._loading && !dirty;
    return `<div class="onboard-card"><h3 class="onboard-card-title">${active ? this.oc.identityApplied : this.oc.yourProposal}</h3><p class="onboard-card-desc">${active ? this.oc.visibleToMembers : this.oc.checkBeforeApply}</p><button class="onboard-btn onboard-btn-primary" data-identity-apply ${!ready || active ? 'disabled' : ''}>${this.oc.applyIdentity}</button>${active ? `<button class="onboard-btn" data-identity-default ${this._loading || isPolling ? 'disabled' : ''}>${this.oc.useDefaultIdentity}</button>` : ''}${this._themeJob?.previousTheme ? `<button class="onboard-btn" data-identity-restore ${this._loading || isPolling ? 'disabled' : ''}>${this.oc.restorePreviousIdentity}</button>` : ''}${dirty ? `<p role="status">${this.oc.pendingColourChanges}</p>` : ''}${theme.gate?.passed === false ? `<p role="status">${this.oc.preparePreviewContrast}</p>` : ''}</div>`;
  }

  private renderLogoSection(theme: ClubTheme | null): string {
    const logo = theme?.logo;
    const logoSrc = logo?.onLight ?? null;
    const awaitingRights = logo && !logo.rightsConfirmedAt;
    return `
      <div class="onboard-card">
        <h3 class="onboard-card-title">${this.oc.clubLogo}</h3>
        ${logoSrc ? `<img class="onboard-logo-preview" src="${escapeHtml(logoSrc)}" alt="${this.oc.logoAlt}" />` : `<p class="onboard-card-desc">${this.oc.noLogoFound}</p>`}
        <div class="onboard-logo-input-group">
          <input type="url" class="onboard-logo-input" data-logo-url-input placeholder="https://www.club.com/logo.png" />
          <button class="onboard-btn onboard-btn-primary" data-logo-url-btn ${this._loading ? 'disabled' : ''}>${this.oc.updateLogo}</button>
        </div>
        <div class="onboard-logo-upload-group">
          <label class="onboard-file-label">
            <input type="file" accept="image/*" data-logo-file-input ${this._loading ? 'disabled' : ''} />
            <span class="onboard-btn">${this.oc.uploadFile}</span>
          </label>
        </div>
        ${logoSrc && awaitingRights ? `
          <div class="onboard-rights">
            <p class="onboard-rights-text">${this.oc.logoRightsNeeded}</p>
            <label class="onboard-rights-label">
              <input type="checkbox" data-rights-checkbox />
              <span>${this.oc.logoRightsConfirm}</span>
            </label>
            <button class="onboard-btn onboard-btn-primary" data-affirm-rights-btn disabled>${this.oc.confirm}</button>
          </div>
        ` : (logoSrc ? `
          <p class="onboard-rights-confirmed">${this.oc.logoRightsConfirmed}</p>
        ` : '')}
      </div>`;
  }

}
