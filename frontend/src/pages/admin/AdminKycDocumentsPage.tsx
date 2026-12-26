import { useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  Download,
  ExternalLink,
  FileCheck2,
  History,
} from "lucide-react";
import { Link } from "react-router-dom";
import { downloadAdminKycDocumentBlob } from "@/api/admin/documents";
import {
  AdminKycDocumentDetailModal,
  AdminKycReviewDialog,
  isDocumentReviewable,
} from "@/components/admin/AdminKycDocumentComponents";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { useAdminKycDocumentsQuery } from "@/hooks/admin/useAdminDocuments";
import {
  formatKycCategoryLabel,
  formatKycFileSize,
  formatKycStatusLabel,
  kycStatusBadgeVariant,
  triggerBlobDownload,
} from "@/lib/kycValidation";
import { extractApiErrorMessage } from "@/lib/validation";
import type {
  KycDocumentRead,
  KycDocumentStatus,
  KycOwnerType,
} from "@/types/documents";

const PAGE_SIZE = 20;

export function AdminKycDocumentsPage() {
  const [ownerType, setOwnerType] = useState<"" | KycOwnerType>("");
  const [category, setCategory] = useState("");
  const [status, setStatus] = useState<"" | KycDocumentStatus>("");
  const [currentOnly, setCurrentOnly] = useState(true);
  const [offset, setOffset] = useState(0);

  const [inspectDocId, setInspectDocId] = useState<string | null>(null);
  const [reviewTarget, setReviewTarget] = useState<{
    doc: KycDocumentRead;
    mode: "approve" | "reject";
  } | null>(null);
  const [feedbackSuccess, setFeedbackSuccess] = useState<string | null>(null);
  const [feedbackError, setFeedbackError] = useState<string | null>(null);
  const [downloadingId, setDownloadingId] = useState<string | null>(null);

  const queryParams = {
    owner_type: ownerType || undefined,
    category: category || undefined,
    status: status || undefined,
    is_current: currentOnly ? true : undefined,
    limit: PAGE_SIZE,
    offset,
  };

  const docsQuery = useAdminKycDocumentsQuery(queryParams, true);
  const items = docsQuery.data?.items ?? [];
  const total = docsQuery.data?.total ?? 0;

  const handleDownload = async (doc: KycDocumentRead, preview: boolean) => {
    setFeedbackError(null);
    setDownloadingId(doc.id);
    try {
      const blob = await downloadAdminKycDocumentBlob(doc.id);
      triggerBlobDownload(blob, doc.original_filename, preview);
    } catch (err) {
      setFeedbackError(extractApiErrorMessage(err));
    } finally {
      setDownloadingId(null);
    }
  };

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="flex items-center gap-2 text-headline-sm font-semibold text-foreground">
            <FileCheck2 className="h-6 w-6 text-primary" aria-hidden="true" />
            KYC Document Review Queue
          </h1>
          <p className="text-body-sm text-secondary-text">
            Inspect and review Driver Driving Licences and Vehicle Registration Certificates independently.
          </p>
        </div>
        <Badge variant="neutral">{total} total</Badge>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Filters</CardTitle>
        </CardHeader>
        <CardContent>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <div className="flex flex-col gap-1">
              <label
                htmlFor="kyc-filter-owner"
                className="text-label-sm font-medium text-foreground"
              >
                Owner Type
              </label>
              <select
                id="kyc-filter-owner"
                value={ownerType}
                onChange={(e) => {
                  setOwnerType(e.target.value as "" | KycOwnerType);
                  setOffset(0);
                }}
                className="rounded border border-input bg-background px-3 py-2 text-body-sm text-foreground"
              >
                <option value="">All Owners</option>
                <option value="driver">Driver</option>
                <option value="vehicle">Vehicle</option>
              </select>
            </div>

            <div className="flex flex-col gap-1">
              <label
                htmlFor="kyc-filter-category"
                className="text-label-sm font-medium text-foreground"
              >
                Category
              </label>
              <select
                id="kyc-filter-category"
                value={category}
                onChange={(e) => {
                  setCategory(e.target.value);
                  setOffset(0);
                }}
                className="rounded border border-input bg-background px-3 py-2 text-body-sm text-foreground"
              >
                <option value="">All Categories</option>
                <option value="driving_license">Driving Licence</option>
                <option value="registration_certificate">
                  Registration Certificate (RC)
                </option>
              </select>
            </div>

            <div className="flex flex-col gap-1">
              <label
                htmlFor="kyc-filter-status"
                className="text-label-sm font-medium text-foreground"
              >
                Status
              </label>
              <select
                id="kyc-filter-status"
                value={status}
                onChange={(e) => {
                  setStatus(e.target.value as "" | KycDocumentStatus);
                  setOffset(0);
                }}
                className="rounded border border-input bg-background px-3 py-2 text-body-sm text-foreground"
              >
                <option value="">All Statuses</option>
                <option value="pending_review">Pending Review</option>
                <option value="approved">Approved</option>
                <option value="rejected">Rejected</option>
                <option value="superseded">Superseded</option>
              </select>
            </div>

            <div className="flex items-end pb-1">
              <label className="flex cursor-pointer items-center gap-2 text-body-sm text-foreground">
                <input
                  type="checkbox"
                  checked={currentOnly}
                  onChange={(e) => {
                    setCurrentOnly(e.target.checked);
                    setOffset(0);
                  }}
                />
                Current versions only
              </label>
            </div>
          </div>
        </CardContent>
      </Card>

      {feedbackSuccess ? (
        <div
          role="status"
          className="flex items-center gap-2 rounded border border-success/30 bg-success-container p-3 text-body-sm text-success-on-container"
        >
          <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{feedbackSuccess}</span>
        </div>
      ) : null}

      {feedbackError ? (
        <div
          role="alert"
          className="flex items-center gap-2 rounded border border-danger/30 bg-danger-container p-3 text-body-sm text-danger-on-container"
        >
          <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{feedbackError}</span>
        </div>
      ) : null}

      <Card>
        <CardContent className="p-0">
          {docsQuery.isLoading ? (
            <p className="p-6 text-body-sm text-secondary-text">
              Loading KYC documents...
            </p>
          ) : docsQuery.isError ? (
            <div
              role="alert"
              className="m-4 flex items-center gap-2 rounded border border-danger/30 bg-danger-container p-3 text-body-sm text-danger-on-container"
            >
              <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{extractApiErrorMessage(docsQuery.error)}</span>
            </div>
          ) : items.length === 0 ? (
            <p className="p-6 text-body-sm text-secondary-text">
              No KYC documents match the selected filters.
            </p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-body-sm">
                <thead className="border-b border-border bg-muted/40 text-label-sm text-secondary-text">
                  <tr>
                    <th className="px-4 py-3">Document</th>
                    <th className="px-4 py-3">Owner / Target</th>
                    <th className="px-4 py-3">Version</th>
                    <th className="px-4 py-3">Status</th>
                    <th className="px-4 py-3">Uploaded</th>
                    <th className="px-4 py-3">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {items.map((doc) => (
                    <tr key={doc.id} className="hover:bg-muted/20">
                      <td className="px-4 py-3">
                        <p className="font-medium text-foreground">
                          {formatKycCategoryLabel(doc.document_category)}
                        </p>
                        <p className="text-label-sm text-secondary-text">
                          {doc.original_filename} ({formatKycFileSize(doc.file_size_bytes)})
                        </p>
                      </td>
                      <td className="px-4 py-3">
                        <p className="capitalize text-foreground">{doc.owner_type}</p>
                        <div className="flex flex-wrap gap-2 text-label-sm">
                          <Link
                            to={`/admin/drivers/${doc.driver_profile_id}`}
                            className="text-primary hover:underline"
                          >
                            Driver
                          </Link>
                          {doc.vehicle_id ? (
                            <Link
                              to={`/admin/vehicles/${doc.vehicle_id}`}
                              className="text-primary hover:underline"
                            >
                              Vehicle
                            </Link>
                          ) : null}
                        </div>
                      </td>
                      <td className="px-4 py-3 font-mono">
                        v{doc.version}
                        {!doc.is_current ? " (old)" : ""}
                      </td>
                      <td className="px-4 py-3">
                        <Badge variant={kycStatusBadgeVariant(doc.status)}>
                          {formatKycStatusLabel(doc.status)}
                        </Badge>
                      </td>
                      <td className="px-4 py-3 text-label-sm text-secondary-text">
                        {new Date(doc.created_at).toLocaleDateString()}
                      </td>
                      <td className="px-4 py-3">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            onClick={() => setInspectDocId(doc.id)}
                          >
                            <History className="mr-1 h-3.5 w-3.5" aria-hidden="true" />
                            Inspect
                          </Button>
                          <Button
                            type="button"
                            variant="secondary"
                            size="sm"
                            disabled={downloadingId === doc.id}
                            onClick={() => {
                              void handleDownload(doc, true);
                            }}
                          >
                            <ExternalLink
                              className="mr-1 h-3.5 w-3.5"
                              aria-hidden="true"
                            />
                            Preview
                          </Button>
                          <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            disabled={downloadingId === doc.id}
                            onClick={() => {
                              void handleDownload(doc, false);
                            }}
                          >
                            <Download className="h-3.5 w-3.5" aria-hidden="true" />
                          </Button>
                          <Button
                            type="button"
                            variant="default"
                            size="sm"
                            disabled={!isDocumentReviewable(doc)}
                            onClick={() => {
                              setFeedbackSuccess(null);
                              setFeedbackError(null);
                              setReviewTarget({ doc, mode: "approve" });
                            }}
                          >
                            Approve
                          </Button>
                          <Button
                            type="button"
                            variant="danger"
                            size="sm"
                            disabled={!isDocumentReviewable(doc)}
                            onClick={() => {
                              setFeedbackSuccess(null);
                              setFeedbackError(null);
                              setReviewTarget({ doc, mode: "reject" });
                            }}
                          >
                            Reject
                          </Button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </CardContent>
      </Card>

      <div className="flex items-center justify-between text-body-sm">
        <span className="text-secondary-text">
          Showing {total === 0 ? 0 : offset + 1}–{Math.min(offset + PAGE_SIZE, total)} of{" "}
          {total}
        </span>
        <div className="flex items-center gap-2">
          <Button
            type="button"
            variant="secondary"
            size="sm"
            disabled={offset === 0}
            onClick={() => setOffset((prev) => Math.max(0, prev - PAGE_SIZE))}
          >
            Previous
          </Button>
          <Button
            type="button"
            variant="secondary"
            size="sm"
            disabled={offset + PAGE_SIZE >= total}
            onClick={() => setOffset((prev) => prev + PAGE_SIZE)}
          >
            Next
          </Button>
        </div>
      </div>

      {inspectDocId ? (
        <AdminKycDocumentDetailModal
          documentId={inspectDocId}
          onClose={() => setInspectDocId(null)}
          onSelectAction={(doc, mode) => {
            setInspectDocId(null);
            setReviewTarget({ doc, mode });
          }}
        />
      ) : null}

      {reviewTarget ? (
        <AdminKycReviewDialog
          document={reviewTarget.doc}
          mode={reviewTarget.mode}
          onClose={() => setReviewTarget(null)}
          onSuccess={(msg) => setFeedbackSuccess(msg)}
        />
      ) : null}
    </div>
  );
}
