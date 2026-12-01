<!-- src/views/NextDayProgress.vue -->
<script setup lang="ts">
import { ref, computed, watchEffect, onMounted, onBeforeUnmount } from 'vue'
import axios from 'axios'
import { useRoute } from 'vue-router'
import KpiCard from '@/components/KpiCard.vue'

interface DockLoad {
  id: string
  load_date?: string
  load_code: string
  load_designation: string
  carrier?: string
  dock: string
  planned_loading_time?: string
  scheduled_time: string
  picks_confirmed: number
  picks_done?: number
  picks_total: number
  pick_pct: number
  picks_percentage?: number
}

const API = 'https://sorting-dashboard-api-208732756826.europe-west4.run.app/dashboard/NextDayProgress'
const ALLOWED_LOAD_CODES = new Set(['PNLMAI', 'PNLMA2', 'PNLPAR', 'DHLFY'])
const POLL_INTERVAL_MS = 5_000
const REQUEST_TIMEOUT_MS = 8_000
const STALE_THRESHOLD_MS = 35_000

const props = withDefaults(defineProps<{
  managedStatus?: boolean
}>(), {
  managedStatus: false
})

const emit = defineEmits<{
  (e: 'status-change', status: 'good' | 'risk' | 'bad'): void
}>()

const route = useRoute()

// Thresholds from specification:
// Groen > 85%, Oranje 50%-85%, Rood < 50% (overridable via ?green=98 if needed)
const greenThreshold = computed(() => {
  const q = Number(route.query.green)
  return Number.isFinite(q) && q > 0 ? q : 85
})
const orangeThreshold = computed(() => {
  const q = Number(route.query.orange)
  return Number.isFinite(q) && q > 0 ? q : 50
})

const rawLoads = ref<DockLoad[]>([])
const hasLoaded = ref(false)
const lastUpdatedMs = ref<number | null>(null)
const connectionError = ref(false)
const nowMs = ref(Date.now())

const timeFormatter = new Intl.DateTimeFormat('nl-NL', {
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit'
})

const lastUpdatedLabel = computed(() => {
  if (lastUpdatedMs.value === null) return ''
  return timeFormatter.format(new Date(lastUpdatedMs.value))
})

const isStale = computed(() => {
  if (connectionError.value) return true
  if (lastUpdatedMs.value === null) return false
  return nowMs.value - lastUpdatedMs.value > STALE_THRESHOLD_MS
})

function formatHhmmssToHhmm(raw?: string | number): string {
  if (!raw) return '00:00'
  const s = String(raw).trim()
  if (s.includes(':')) return s.slice(0, 5)
  const digits = s.replace(/\D/g, '').padStart(6, '0')
  return `${digits.slice(0, 2)}:${digits.slice(2, 4)}`
}

function normalizeIncomingLoads(incoming: any[]): DockLoad[] {
  return incoming
    .map((item, idx) => {
      const rawCode = String(item.load_code ?? '').trim()
      // Extract clean code if legacy mock had date prefix like "23/10/26 PNLPAR"
      const cleanCode = rawCode.split(/\s+/).pop() || rawCode
      const confirmed = Number(item.picks_confirmed ?? item.picks_done ?? 0)
      const total = Number(item.picks_total ?? 0)
      const pct =
        item.pick_pct !== undefined && item.pick_pct !== null
          ? Number(item.pick_pct)
          : item.picks_percentage !== undefined
          ? Math.round(Number(item.picks_percentage))
          : total > 0
          ? Math.round((confirmed / total) * 100)
          : 0

      return {
        id: item.id || `load-${cleanCode.toLowerCase()}-${idx}`,
        load_date: item.load_date,
        load_code: cleanCode,
        load_designation: String(item.load_designation || item.carrier || cleanCode).trim(),
        dock: String(item.dock || '—').trim(),
        planned_loading_time: String(item.planned_loading_time || ''),
        scheduled_time: item.scheduled_time
          ? String(item.scheduled_time).slice(0, 5)
          : formatHhmmssToHhmm(item.planned_loading_time),
        picks_confirmed: confirmed,
        picks_total: total,
        pick_pct: pct
      }
    })
    .filter((l) => ALLOWED_LOAD_CODES.has(l.load_code))
}

// Chronological sort from earliest upcoming departure to latest (matching ORDER BY cghdch, cgccha)
const sortedLoads = computed<DockLoad[]>(() => {
  return [...rawLoads.value].sort((a, b) => {
    const normTime = (t: string) => {
      const [h, m] = t.split(':').map(Number)
      return h < 6 ? (h + 24) * 60 + m : h * 60 + m
    }
    const diff = normTime(a.scheduled_time) - normTime(b.scheduled_time)
    return diff !== 0 ? diff : a.load_code.localeCompare(b.load_code)
  })
})

// Earliest scheduled_time (can include 1, 2 or more simultaneous loads)
const earliestTime = computed(() => sortedLoads.value[0]?.scheduled_time ?? null)

const earliestLoads = computed(() => {
  if (!earliestTime.value) return []
  return sortedLoads.value.filter((l) => l.scheduled_time === earliestTime.value)
})

function isEarliestMoment(load: DockLoad) {
  return earliestTime.value !== null && load.scheduled_time === earliestTime.value
}

function dialClass(pct: number): 'good' | 'warn' | 'bad' {
  if (pct > greenThreshold.value) return 'good'
  if (pct >= orangeThreshold.value) return 'warn'
  return 'bad'
}

// Background status reflects the earliest pickup moment(s):
// Groen > 85%, Oranje 50%-85%, Rood < 50%
const computedStatus = computed<'good' | 'risk' | 'bad'>(() => {
  if (!earliestLoads.value.length) return 'good'
  const activeEarliest = earliestLoads.value.filter((l) => l.picks_total > 0)
  const group = activeEarliest.length ? activeEarliest : earliestLoads.value
  const minPct = Math.min(...group.map((l) => l.pick_pct))
  if (minPct > greenThreshold.value) return 'good'
  if (minPct >= orangeThreshold.value) return 'risk'
  return 'bad'
})

const topKpis = computed(() => {
  const confirmedPicks = sortedLoads.value.reduce((acc, l) => acc + l.picks_confirmed, 0)
  const totalPicks = sortedLoads.value.reduce((acc, l) => acc + l.picks_total, 0)
  const openPicks = Math.max(0, totalPicks - confirmedPicks)
  return [
    {
      label: 'Openstaande Picks',
      value: openPicks,
      unit: 'picks'
    },
    {
      label: 'Geconfirmde Picks',
      value: confirmedPicks,
      unit: 'picks'
    }
  ]
})

const historyText = computed(() => {
  if (!earliestLoads.value.length) {
    return hasLoaded.value ? 'Geen actieve loads gevonden voor vandaag' : 'Reflex gegevens laden…'
  }
  const first = earliestLoads.value[0]
  const designations = earliestLoads.value
    .map((l) => `${l.load_designation} (${l.dock})`)
    .join(' & ')
  return `Eerstvolgende load: ${first.scheduled_time} · ${designations}`
})

function setBodyColor(s: string) {
  document.body.classList.remove('status-good', 'status-risk', 'status-bad')
  document.body.classList.add(`status-${s}`)
}

watchEffect(() => {
  emit('status-change', computedStatus.value)
  if (!props.managedStatus) {
    setBodyColor(computedStatus.value)
  }
})

let fetchInFlight = false
let pollTimer: ReturnType<typeof setInterval> | null = null
let clockTimer: ReturnType<typeof setInterval> | null = null

const fetchData = async () => {
  if (fetchInFlight) return
  fetchInFlight = true
  try {
    const signal =
      typeof AbortSignal !== 'undefined' && typeof AbortSignal.timeout === 'function'
        ? AbortSignal.timeout(REQUEST_TIMEOUT_MS)
        : undefined
    const res = await axios.get(API, {
      params: { _ts: Date.now() },
      timeout: REQUEST_TIMEOUT_MS,
      ...(signal ? { signal } : {})
    })
    if (Array.isArray(res.data?.loads)) {
      const normalized = normalizeIncomingLoads(res.data.loads)
      if (normalized.length > 0) {
        rawLoads.value = normalized
      }
      hasLoaded.value = true
      lastUpdatedMs.value = Date.now()
      nowMs.value = lastUpdatedMs.value
      connectionError.value = false
    }
  } catch {
    // Behoud laatst bekende live data; toon verbindingswaarschuwing in plaats van mock-data
    connectionError.value = true
  } finally {
    fetchInFlight = false
  }
}

onMounted(() => {
  emit('status-change', computedStatus.value)
  if (!props.managedStatus) {
    setBodyColor(computedStatus.value)
  }
  fetchData()
  pollTimer = setInterval(fetchData, POLL_INTERVAL_MS)
  clockTimer = setInterval(() => {
    nowMs.value = Date.now()
  }, 5_000)
})

onBeforeUnmount(() => {
  if (pollTimer) clearInterval(pollTimer)
  if (clockTimer) clearInterval(clockTimer)
})
</script>

<template>
  <div class="nd-shell">
    <header class="nd-header">Next Day Progress</header>

    <main class="nd-main">
      <!-- Top KPI section: 2 side-by-side KpiCards (Openstaande Picks & Geconfirmde Picks) -->
      <section class="kpi-area nd-kpi-area">
        <div class="kpis">
          <KpiCard
            v-for="k in topKpis"
            :key="k.label"
            v-bind="k"
          />
        </div>
      </section>

      <div class="nd-subbar">
        <p class="history nd-history">{{ historyText }}</p>
        <span
          v-if="lastUpdatedLabel"
          class="nd-live-pill"
          :class="{ 'is-stale': isStale }"
        >
          <span class="nd-live-dot" aria-hidden="true"></span>
          <template v-if="connectionError">
            Geen verbinding · {{ lastUpdatedLabel }}
          </template>
          <template v-else-if="isStale">
            Vertraagd · {{ lastUpdatedLabel }}
          </template>
          <template v-else>
            Live · {{ lastUpdatedLabel }}
          </template>
        </span>
        <span v-else-if="connectionError" class="nd-live-pill is-stale">
          <span class="nd-live-dot" aria-hidden="true"></span>
          Verbinding opnieuw proberen…
        </span>
      </div>

      <!-- Chronological load rows from top (earliest) to bottom: PNLMAI, PNLMA2, PNLPAR, DHLFY -->
      <section v-if="sortedLoads.length" class="people-list pickup-list">
        <div
          v-for="load in sortedLoads"
          :key="load.id"
          class="person-bar pickup-card"
          :class="[
            { 'is-next': isEarliestMoment(load) },
            `card-${dialClass(load.pick_pct)}`
          ]"
        >
          <!-- Top row of card: Planned Loading Time + Dock + Load Designation + Dial -->
          <div class="pickup-top">
            <div class="pickup-left">
              <div
                class="time-badge"
                :class="isEarliestMoment(load) ? `badge-${dialClass(load.pick_pct)}` : ''"
              >
                <span class="time-main">{{ load.scheduled_time }}</span>
                <span class="time-dock">{{ load.dock }}</span>
              </div>

              <div class="carrier-block">
                <div class="carrier-line">
                  <span class="carrier-title">{{ load.load_designation }}</span>
                  <span class="carrier-code-inline">{{ load.load_code }}</span>
                  <span
                    v-if="isEarliestMoment(load)"
                    class="next-badge"
                    :class="`badge-${dialClass(load.pick_pct)}`"
                  >
                    EERSTVOLGEND
                  </span>
                </div>
                <div class="meta-line">
                  <span class="meta-code">{{ load.load_code }}</span>
                  <span class="meta-sep">•</span>
                  <span>Geplande laadtijd: {{ load.scheduled_time }}</span>
                  <span class="meta-sep">•</span>
                  <span class="meta-status">Dock: {{ load.dock }}</span>
                </div>
              </div>
            </div>

            <div
              class="dial pickup-dial"
              :class="dialClass(load.pick_pct)"
              :style="{ '--value': Math.round(load.pick_pct) }"
            >
              <span>{{ Math.round(load.pick_pct) }}%</span>
            </div>
          </div>

          <!-- Bottom row of card: Single full-width progress bar for Confirmed Picks -->
          <div class="pickup-bar-single">
            <div class="prog-head">
              <span class="prog-label">Geconfirmde Picks</span>
              <span class="prog-val">
                <strong>{{ load.picks_confirmed.toLocaleString('nl-NL') }}</strong> /
                {{ load.picks_total.toLocaleString('nl-NL') }} picks
                ({{ Math.round(load.pick_pct) }}%)
              </span>
            </div>
            <div class="prog-track">
              <div
                class="prog-fill"
                :class="`fill-${dialClass(load.pick_pct)}`"
                :style="{ width: `${Math.min(100, Math.max(0, load.pick_pct))}%` }"
              ></div>
            </div>
          </div>
        </div>
      </section>

      <section v-else class="nd-empty">
        <p>{{ connectionError ? 'Kan geen verbinding maken met Reflex API — opnieuw proberen…' : 'Next Day loads laden…' }}</p>
      </section>
    </main>
  </div>
</template>

<style scoped>
.nd-shell {
  position: relative;
  display: flex;
  flex-direction: column;
  flex: 1 1 0;
  inline-size: 100%;
  block-size: 100%;
  min-block-size: 0;
  overflow: hidden;
  container: nd-view / size;
}

.nd-header {
  flex: 0 0 clamp(32px, 9.5cqh, 108px);
  background: var(--clr-header);
  color: var(--clr-text-light);
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: clamp(1rem, min(5.8cqi, 5.2cqh), 4.8rem);
  font-weight: 700;
  letter-spacing: 0.05em;
  text-transform: uppercase;
  padding-inline: 2cqi;
  box-sizing: border-box;
  z-index: 2;
}

.nd-main {
  flex: 1 1 0;
  min-block-size: 0;
  display: flex;
  flex-direction: column;
  padding: clamp(5px, 1.3cqh, 20px) clamp(8px, 2cqi, 32px) clamp(6px, 1.6cqh, 22px);
  gap: clamp(4px, 0.95cqh, 14px);
  box-sizing: border-box;
  overflow: hidden;
}

.nd-kpi-area {
  flex: 0 0 clamp(56px, 16cqh, 185px);
  min-block-size: 0;
  display: flex;
  justify-content: center;
  align-items: stretch;
}

.nd-kpi-area .kpis {
  gap: clamp(8px, 2.4cqi, 36px);
}

.nd-kpi-area :deep(.kpi-card) {
  display: flex;
  flex-direction: column;
  justify-content: center;
  padding: clamp(4px, 1cqh, 16px) clamp(6px, 1.4cqi, 20px);
  min-block-size: 0;
}

.nd-kpi-area :deep(.kpi-value) {
  font-size: clamp(1.25rem, min(7.2cqi, 6.6cqh), 4.8rem);
  line-height: 1;
  font-variant-numeric: tabular-nums;
}

.nd-kpi-area :deep(.kpi-title) {
  font-size: clamp(0.65rem, min(2.3cqi, 2cqh), 1.55rem);
  line-height: 1.1;
}

.nd-kpi-area :deep(.kpi-label) {
  font-size: clamp(0.55rem, min(1.7cqi, 1.5cqh), 1.15rem);
  margin-top: clamp(2px, 0.35cqh, 6px);
}

.nd-subbar {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: clamp(6px, 1.2cqi, 18px);
  flex-wrap: wrap;
}

.nd-history {
  margin: 0;
  font-size: clamp(0.64rem, min(2cqi, 1.8cqh), 1.35rem);
  font-weight: 600;
  line-height: 1.2;
  opacity: 0.95;
}

.nd-live-pill {
  display: inline-flex;
  align-items: center;
  gap: 0.4em;
  padding: 0.16em 0.65em;
  border-radius: 999px;
  background: rgba(0, 0, 0, 0.25);
  color: #ffffff;
  font-size: clamp(0.56rem, min(1.5cqi, 1.4cqh), 1rem);
  font-weight: 700;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.nd-live-pill.is-stale {
  background: rgba(180, 83, 9, 0.92);
}

.nd-live-dot {
  width: 0.55em;
  height: 0.55em;
  border-radius: 50%;
  background: #4ade80;
  box-shadow: 0 0 0 2px rgba(74, 222, 128, 0.3);
  flex-shrink: 0;
}

.nd-live-pill.is-stale .nd-live-dot {
  background: #fde047;
  box-shadow: none;
}

.pickup-list {
  flex: 1 1 0;
  min-block-size: 0;
  display: grid;
  grid-auto-rows: minmax(0, 1fr);
  gap: clamp(4px, 1.1cqh, 14px);
  margin-top: 0;
}

.pickup-card {
  height: 100% !important;
  min-height: 0 !important;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  align-items: stretch;
  padding: clamp(5px, 1.1cqh, 16px) clamp(8px, 1.8cqi, 28px);
  background: rgba(232, 240, 250, 0.95);
  border-radius: 0 clamp(0.45rem, 1cqi, 1rem) 0 0;
  border-left: clamp(5px, 0.9cqi, 16px) solid var(--clr-header);
  box-shadow: 0 5px 16px rgba(0, 0, 0, 0.18);
  box-sizing: border-box;
  overflow: hidden;
}

.pickup-card.is-next {
  background: #ffffff;
  box-shadow: 0 8px 22px rgba(0, 0, 0, 0.28);
}

.pickup-card.is-next.card-good {
  border-left-color: #0b7c4b;
}

.pickup-card.is-next.card-warn {
  border-left-color: #ff9c2a;
}

.pickup-card.is-next.card-bad {
  border-left-color: #d6252c;
}

/* Top part of each pickup card */
.pickup-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: clamp(6px, 1.5cqi, 24px);
  min-block-size: 0;
}

.pickup-left {
  display: flex;
  align-items: center;
  gap: clamp(6px, 1.6cqi, 26px);
  min-inline-size: 0;
  flex: 1 1 auto;
}

.time-badge {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  background: var(--clr-header);
  color: #ffffff;
  border-radius: clamp(0.3rem, 0.6cqi, 0.6rem);
  padding: clamp(3px, 0.55cqh, 10px) clamp(6px, 1.2cqi, 20px);
  min-inline-size: clamp(54px, 10cqi, 170px);
  text-align: center;
  flex-shrink: 0;
}

.badge-good {
  background: #0b7c4b !important;
}

.badge-warn {
  background: #ff9c2a !important;
}

.badge-bad {
  background: #d6252c !important;
}

.time-main {
  font-size: clamp(0.8rem, min(3.2cqi, 2.7cqh), 2.3rem);
  font-weight: 800;
  line-height: 1.05;
  font-variant-numeric: tabular-nums;
}

.time-dock {
  font-size: clamp(0.5rem, min(1.5cqi, 1.25cqh), 1rem);
  font-weight: 700;
  letter-spacing: 0.03em;
  opacity: 0.92;
  margin-top: 0.15cqh;
  white-space: nowrap;
}

.carrier-block {
  display: flex;
  flex-direction: column;
  gap: clamp(1px, 0.3cqh, 5px);
  min-inline-size: 0;
}

.carrier-line {
  display: flex;
  align-items: center;
  gap: clamp(4px, 0.9cqi, 14px);
  flex-wrap: wrap;
  min-inline-size: 0;
}

.carrier-title {
  font-size: clamp(0.78rem, min(3cqi, 2.5cqh), 2.15rem);
  font-weight: 800;
  color: var(--clr-text-dark);
  line-height: 1.1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.carrier-code-inline {
  display: none;
  font-size: clamp(0.55rem, min(1.7cqi, 1.4cqh), 0.95rem);
  font-weight: 800;
  color: #334155;
}

.next-badge {
  background: #0b7c4b;
  color: #ffffff;
  font-size: clamp(0.48rem, min(1.3cqi, 1.1cqh), 0.95rem);
  font-weight: 800;
  padding: 0.2em 0.65em;
  border-radius: 999px;
  letter-spacing: 0.04em;
  white-space: nowrap;
}

.meta-line {
  display: flex;
  align-items: center;
  gap: clamp(4px, 0.7cqi, 10px);
  font-size: clamp(0.6rem, min(1.6cqi, 1.45cqh), 1.2rem);
  color: #334155;
  font-weight: 600;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.meta-code {
  font-weight: 800;
  color: #0f172a;
}

.meta-sep {
  opacity: 0.5;
}

.meta-status {
  color: var(--clr-header);
  font-weight: 700;
}

.pickup-dial {
  --size: clamp(28px, min(7.5cqi, 5.4cqh), 64px);
  flex-shrink: 0;
  font-size: clamp(0.62rem, min(2cqi, 1.6cqh), 1.35rem);
}

/* Bottom part of each pickup card: single full-width progress bar */
.pickup-bar-single {
  display: flex;
  flex-direction: column;
  gap: clamp(2px, 0.4cqh, 6px);
  width: 100%;
  margin-top: clamp(2px, 0.4cqh, 6px);
}

.prog-head {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  gap: 8px;
  font-size: clamp(0.58rem, min(1.7cqi, 1.45cqh), 1.2rem);
  color: var(--clr-text-dark);
}

.prog-label {
  font-weight: 800;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  color: #1e293b;
  white-space: nowrap;
}

.prog-val {
  font-variant-numeric: tabular-nums;
  font-weight: 600;
  color: #334155;
  white-space: nowrap;
}

.prog-val strong {
  font-weight: 800;
  color: #0f172a;
}

.prog-track {
  width: 100%;
  height: clamp(6px, 1.4cqh, 18px);
  background: #cbd5e1;
  border-radius: 999px;
  overflow: hidden;
  box-shadow: inset 0 1px 3px rgba(0, 0, 0, 0.18);
}

.prog-fill {
  height: 100%;
  border-radius: 999px;
  transition: width 0.4s ease;
}

.fill-good {
  background: linear-gradient(90deg, #0b7c4b 0%, #13c38b 100%);
}

.fill-warn {
  background: linear-gradient(90deg, #d97706 0%, #ff9c2a 100%);
}

.fill-bad {
  background: linear-gradient(90deg, #b91c1c 0%, #d6252c 100%);
}

.nd-empty {
  flex: 1 1 0;
  display: grid;
  place-content: center;
  text-align: center;
  font-size: clamp(0.85rem, min(2.5cqi, 2.2cqh), 1.6rem);
  font-weight: 600;
  opacity: 0.9;
}

/* Compact tile adaptation (e.g. WarehouseMetaDashboard 2x4 iframes ~408x508) */
@container nd-view (max-height: 660px) {
  .nd-kpi-area {
    flex-basis: clamp(46px, 14.5cqh, 96px);
  }

  .meta-line {
    display: none;
  }

  .carrier-code-inline {
    display: inline;
  }

  .prog-label {
    display: none;
  }

  .prog-head {
    justify-content: flex-end;
  }

  .pickup-card {
    padding: 4px 8px;
  }
}

@container nd-view (max-width: 560px) {
  .meta-line {
    display: none;
  }

  .carrier-code-inline {
    display: inline;
  }

  .prog-label {
    display: none;
  }

  .prog-head {
    justify-content: flex-end;
  }
}
</style>
