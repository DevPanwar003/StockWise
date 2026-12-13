import { useEffect, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { useSession } from '../SessionGate'
import { request, type Choices, type Dataset } from '../forecast-studio/api'

export type PlanningScope = {
  version: number
  product: string
  store: string | null
  origin?: string | null
}

export function planningLink(path: string, workspace: string, scope: PlanningScope, kind?: string) {
  const params = new URLSearchParams({
    workspace, dataset: String(scope.version), product: scope.product, store: scope.store ?? '',
  })
  if (scope.origin) params.set('origin', scope.origin)
  if (kind) params.set('kind', kind)
  return path + '?' + params
}

export function usePlanningContext() {
  const [params] = useSearchParams()
  const { tenant, demo } = useSession()
  const workspace = demo ? 'demo' : tenant
  const query = params.toString()
  const [result, setResult] = useState<{ query: string; workspace: string; scope?: PlanningScope; warning?: string }>()
  useEffect(() => {
    const params = new URLSearchParams(query)
    if (!params.has('dataset')) return
    const controller = new AbortController()
    const version = Number(params.get('dataset'))
    const product = params.get('product')
    const store = params.get('store') || null
    const origin = params.get('origin')
    async function validate() {
      if (!product?.trim() || product.length > 4096 || (store?.length ?? 0) > 4096 || !params.has('store')
        || !Number.isSafeInteger(version) || version < 1 || !workspace || params.get('workspace') !== workspace) {
        throw Error('This link does not match this workspace. Choose the product and store here.')
      }
      const { dataset } = await request<{ dataset: Dataset | null }>('', controller.signal)
      if (dataset?.version !== version || dataset.store_mapped !== Boolean(store)) throw Error('The active dataset or store scope changed.')
      await request<Choices>('/models', controller.signal, { version, product, store })
      if (!controller.signal.aborted) setResult({ query, workspace, scope: {
        version, product, store, origin: origin && /^\d{4}-\d{2}-\d{2}$/.test(origin) ? origin : null,
      } })
    }
    void validate().catch(() => {
      if (!controller.signal.aborted) setResult({ query, workspace, warning:
        'The linked series could not be verified for the active dataset and workspace. Choose a product and store here.' })
    })
    return () => controller.abort()
  }, [query, workspace])
  const current = result?.query === query && result.workspace === workspace ? result : undefined
  return { workspace, scope: current?.scope, warning: current?.warning, checking: params.has('dataset') && !current }
}
