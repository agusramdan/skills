export const ODOO_VERSIONS = Array.from({ length: 8 }, (_, index) => String(index + 13));
export const POSTGRES_VERSIONS = Array.from({ length: 9 }, (_, index) => String(index + 10));

export function defaultPostgres(version) {
  return String(Number(version) - 2);
}
