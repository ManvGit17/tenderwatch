// Aliases over the generated OpenAPI types (schema.d.ts, from `npm run gen:api`); never hand-written.
import type { components } from "./schema";

type S = components["schemas"];
export type Meta = S["Meta"];
export type BuyerRow = S["BuyerRow"];
export type BuyerPage = S["BuyerPage"];
export type TenderRow = S["TenderRow"];
export type TenderPage = S["TenderPage"];
export type TenderDetail = S["TenderDetail"];
export type SupplierRow = S["SupplierRow"];
export type SupplierPage = S["SupplierPage"];
export type SupplierDetail = S["SupplierDetail"];
export type ExplanationOut = S["ExplanationOut"];
export type Citation = S["Citation"];
export type EgoGraph = S["EgoGraph"];
export type GraphNode = S["GraphNode"];

export interface Page<T> {
  items: T[];
  next_cursor: string | null;
}
export type ReviewOut = S["ReviewOut"];
export type ReviewIn = S["ReviewIn"];
export type DebarmentPage = S["DebarmentPage"];
export type Debarment = S["Debarment"];
