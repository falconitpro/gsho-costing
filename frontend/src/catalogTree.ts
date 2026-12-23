/** Both the catalogue overview and the equipment browser must use the same visible tree. */
export type CatalogTree = { factory_id: string; factory: string; types: { machine_type: string; models: { id: string; model: string; trademark?: string; brand_name: string; status: string; image_url?: string; executions: { id: string; name: string; brand_name: string; status: string; params: number; images: number; source_deal_id: string | null }[] }[] }[] }[];

export const catalogTreePath = (canEdit: boolean) => `/api/catalog/tree?include_pending=${canEdit}`;

export const catalogModels = (tree: CatalogTree) => tree.flatMap((f) => f.types.flatMap((t) => t.models.map((m) => ({ ...m, machine_type: t.machine_type, factory: f.factory, factory_id: f.factory_id }))));

export function catalogTreeCounts(tree: CatalogTree) {
  const models = catalogModels(tree);
  return { models: models.length, execs: models.reduce((total, model) => total + model.executions.length, 0) };
}
