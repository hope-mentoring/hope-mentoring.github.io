export const CONTRACT_VERSION = 1;
export const KINDS = [
	"prepare",
	"analyze",
	"review",
	"generate"
];
export const PHASES = [
	"CHECKING_RESOURCES",
	"LOADING_RUNTIME",
	"READING_DOCUMENT",
	"REVIEWING",
	"WRITING_WORKBOOK"
];
export const ERROR_CODES = [
	"BROWSER_NOT_SUPPORTED",
	"RUNTIME_LOAD_FAILED",
	"RUNTIME_VERSION_MISMATCH",
	"REQUEST_INVALID",
	"STALE_DOCUMENT",
	"WORKER_BUSY",
	"FILE_NAME_INVALID",
	"FILE_TYPE_UNSUPPORTED",
	"FILE_SIGNATURE_MISMATCH",
	"FILE_READ_FAILED",
	"DOCUMENT_RESOURCE_LIMIT",
	"HWP_PROTECTED",
	"HWP_STRUCTURE_UNSUPPORTED",
	"HWPX_INVALID_ARCHIVE",
	"MENTOR_NAME_NOT_FOUND",
	"ACTIVITY_NOT_FOUND",
	"ACTIVITY_TIME_INVALID",
	"PERSONAL_INFO_INVALID",
	"WORKBOOK_VALIDATION_FAILED",
	"CONFIRMATION_REQUIRED",
	"INTERNAL_ERROR"
];
export const ISSUE_CODES = [
	"MENTOR_NAME_MISMATCH",
	"ACTIVITY_MONTH_MISMATCH",
	"FILE_NAME_INVALID",
	"ACTIVITY_COUNT_EXCEEDED",
	"ACTIVITY_DATE_INVALID",
	"ACTIVITY_TIME_NOT_FOUND",
	"ACTIVITY_TIME_INVALID",
	"WORKBOOK_VALIDATION_FAILED",
	"ACTIVITY_OVERNIGHT"
];
export function record(value) {
	return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}
export function exactKeys(value, keys) {
	return Object.keys(value).length === keys.length && keys.every((key) => Object.hasOwn(value, key));
}
export function safeCode(value) {
	return typeof value === "string" && ERROR_CODES.includes(value) ? value : "INTERNAL_ERROR";
}
export function validSnapshot(value) {
	if (!record(value) || !exactKeys(value, [
		"mentorName",
		"sourceFileName",
		"outputFileName",
		"rows",
		"issues",
		"canCreate",
		"counts"
	]) || typeof value.mentorName !== "string" || value.mentorName.length > 100 || typeof value.sourceFileName !== "string" || value.sourceFileName.length > 255 || typeof value.outputFileName !== "string" || value.outputFileName.length > 255 || typeof value.canCreate !== "boolean" || !Array.isArray(value.rows) || value.rows.length > 200 || !Array.isArray(value.issues) || value.issues.length > 1e3 || !record(value.counts) || !exactKeys(value.counts, [
		"candidateCount",
		"validRowCount",
		"invalidRowCount"
	]) || Object.values(value.counts).some((n) => !Number.isSafeInteger(n) || Number(n) < 0 || Number(n) > 200)) return false;
	return value.rows.every((row) => record(row) && exactKeys(row, [
		"rowId",
		"date",
		"startTime",
		"endTime",
		"duration",
		"content",
		"origin"
	]) && typeof row.rowId === "string" && /^[A-Za-z0-9_-]{1,64}$/.test(row.rowId) && typeof row.content === "string" && row.content.length <= 100 && (row.origin === "document" || row.origin === "manual") && [
		row.date,
		row.startTime,
		row.endTime,
		row.duration
	].every((n) => n === null || typeof n === "string" && n.length <= 8)) && value.issues.every((item) => record(item) && exactKeys(item, [
		"code",
		"severity",
		"rowIds"
	]) && ISSUE_CODES.includes(item.code) && (item.severity === "error" || item.severity === "warning") && Array.isArray(item.rowIds) && item.rowIds.length <= 200 && item.rowIds.every((id) => typeof id === "string" && /^[A-Za-z0-9_-]{1,64}$/.test(id)));
}
export function validRequest(value) {
	if (!record(value) || value.contractVersion !== CONTRACT_VERSION || !exactKeys(value, [
		"contractVersion",
		"buildId",
		"requestId",
		"documentId",
		"kind",
		"payload"
	]) || !Number.isSafeInteger(value.requestId) || Number(value.requestId) < 1 || typeof value.buildId !== "string" || !/^[a-f0-9]{64}$/.test(value.buildId) || !KINDS.includes(value.kind) || !record(value.payload)) return false;
	if (value.kind === "prepare") return value.documentId === null && exactKeys(value.payload, []);
	if (typeof value.documentId !== "string" || !/^[A-Za-z0-9_-]{1,100}$/.test(value.documentId)) return false;
	if (value.kind === "analyze") return exactKeys(value.payload, ["file"]) && typeof File !== "undefined" && value.payload.file instanceof File;
	if (value.kind === "review") return exactKeys(value.payload, ["analysis"]) && validSnapshot(value.payload.analysis);
	const personal = value.payload.personal, confirmation = value.payload.confirmation;
	return exactKeys(value.payload, [
		"analysis",
		"personal",
		"confirmation"
	]) && validSnapshot(value.payload.analysis) && record(personal) && exactKeys(personal, [
		"birth6",
		"portalId",
		"affiliation"
	]) && typeof personal.birth6 === "string" && personal.birth6.length <= 6 && typeof personal.portalId === "string" && personal.portalId.length <= 100 && typeof personal.affiliation === "string" && personal.affiliation.length <= 50 && (confirmation === null || record(confirmation) && exactKeys(confirmation, [
		"version",
		"sourceFileName",
		"outputFileName",
		"mentorName",
		"dates",
		"codes"
	]) && confirmation.version === 1 && typeof confirmation.sourceFileName === "string" && confirmation.sourceFileName.length <= 255 && typeof confirmation.outputFileName === "string" && confirmation.outputFileName.length <= 255 && typeof confirmation.mentorName === "string" && confirmation.mentorName.length <= 100 && Array.isArray(confirmation.dates) && confirmation.dates.length <= 200 && confirmation.dates.every((row) => record(row) && exactKeys(row, ["rowId", "date"]) && typeof row.rowId === "string" && row.rowId.length <= 64 && (row.date === null || typeof row.date === "string" && row.date.length <= 8)) && Array.isArray(confirmation.codes) && confirmation.codes.length <= 2 && confirmation.codes.every((code) => code === "MENTOR_NAME_MISMATCH" || code === "ACTIVITY_MONTH_MISMATCH"));
}
export function response(request, status, body) {
	return {
		contractVersion: CONTRACT_VERSION,
		buildId: request.buildId,
		requestId: request.requestId,
		documentId: request.documentId,
		kind: request.kind,
		status,
		...body
	};
}
export function manifestDescriptor(manifest) {
	return {
		manifestVersion: manifest.manifestVersion,
		contractVersion: manifest.contractVersion,
		runtime: manifest.runtime,
		resources: manifest.resources
	};
}
export function validManifest(value) {
	if (!record(value) || !exactKeys(value, [
		"manifestVersion",
		"contractVersion",
		"runtime",
		"resources",
		"buildId"
	]) || value.manifestVersion !== 1 || value.contractVersion !== CONTRACT_VERSION || typeof value.runtime !== "string" || !/^[0-9]+\.[0-9]+\.[0-9]+$/.test(value.runtime) || typeof value.buildId !== "string" || !/^[a-f0-9]{64}$/.test(value.buildId) || !Array.isArray(value.resources) || value.resources.length < 10 || value.resources.length > 30) return false;
	const paths = new Set();
	let total = 0;
	for (const item of value.resources) {
		if (!record(item) || !exactKeys(item, [
			"path",
			"size",
			"sha256"
		]) || typeof item.path !== "string" || !/^(?:worker\.js|protocol\.js|core\.py|xls_styles\.py|vendor\/(?:manifest\.json|template\.xls|activity_parser\.py|wheels\/[\w.-]+\.whl|runtime\/(?:pyodide-lock\.json|pyodide\.mjs|pyodide\.asm\.mjs|pyodide\.asm\.wasm|python_stdlib\.zip)))$/.test(item.path) || paths.has(item.path) || !Number.isSafeInteger(item.size) || Number(item.size) < 1 || Number(item.size) > 20 * 1024 * 1024 || typeof item.sha256 !== "string" || !/^[a-f0-9]{64}$/.test(item.sha256)) return false;
		paths.add(item.path);
		total += Number(item.size);
	}
	return total <= 32 * 1024 * 1024 && [
		"worker.js",
		"protocol.js",
		"core.py",
		"xls_styles.py",
		"vendor/manifest.json",
		"vendor/template.xls",
		"vendor/activity_parser.py",
		"vendor/runtime/pyodide.mjs",
		"vendor/runtime/pyodide.asm.mjs",
		"vendor/runtime/pyodide.asm.wasm",
		"vendor/runtime/pyodide-lock.json",
		"vendor/runtime/python_stdlib.zip"
	].every((path) => paths.has(path));
}
