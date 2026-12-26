import { useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  Download,
  ExternalLink,
  FileText,
  History,
  X,
} from "lucide-react";
import { downloadAdminKycDocumentBlob } from "@/api/admin/documents";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  useAdminDriverKycDocumentsQuery,
  useAdminKycDocumentDetailQuery,
  useAdminVehicleKycDocumentsQuery,
  useApproveAdminKycDocumentMutation,
  useRejectAdminKycDocumentMutation,
} from "@/hooks/admin/useAdminDocuments";
import {
  formatKycCategoryLabel,
  formatKycFileSize,
  formatKycStatusLabel,
  kycStatusBadgeVariant,
  triggerBlobDownload,
} from "@/lib/kycValidation";
import { extractApiErrorMessage } from "@/lib/validation";
import type { KycDocumentRead } from "@/types/documents";

export function isDocumentReviewable(doc: KycDocumentRead): boolean {
  return doc.is_current && doc.status === "pending_review";
}

interface AdminKycReviewDialogProps {
  document: KycDocumentRead;
  mode: "approve" | "reject";
  onClose: () => void;
  onSuccess: (message: string) => void;
}

export function AdminKycReviewDialog({
  document: doc,
  mode,
  onClose,
  onSuccess,
}: AdminKycReviewDialogProps) {
  const [reason, setReason] = useState("");
  const [validationError, setValidationError] = useState<string | null>(null);

  const approveMutation = useApproveAdminKycDocumentMutation();
  const rejectMutation = useRejectAdminKycDocumentMutation();
  const isSubmitting = approveMutation.isPending || rejectMutation.isPending;

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    setValidationError(null);

    const trimmed = reason.trim();
    if (mode === "reject") {
      if (trimmed.length < 5 || trimmed.length > 500) {
        setValidationError("Rejection reason must be between 5 and 500 characters.");
        return;
      }
    } else if (trimmed.length > 500) {
      setValidationError("Optional note must be at most 500 characters.");
      return;
    }

    try {
      if (mode === "approve") {
        await approveMutation.mutateAsync({
          documentId: doc.id,
          payload: trimmed ? { reason: trimmed } : {},
        });
        onSuccess(
          `${formatKycCategoryLabel(doc.document_category)} (v${doc.version}) approved.`,
        );
      } else {
        await rejectMutation.mutateAsync({
          documentId: doc.id,
          payload: { reason: trimmed },
        });
        onSuccess(
          `${formatKycCategoryLabel(doc.document_category)} (v${doc.version}) rejected.`,
        );
      }
      onClose();
    } catch (err) {
      setValidationError(extractApiErrorMessage(err));
    }
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label={mode === "approve" ? "Approve KYC Document" : "Reject KYC Document"}
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4"
    >
      <div className="w-full max-w-md rounded-lg border border-border bg-card p-5 shadow-lg">
        <div className="flex items-start justify-between gap-2">
          <div>
            <h3 className="text-title-md font-semibold text-foreground">
              {mode === "approve" ? "Approve KYC Document" : "Reject KYC Document"}
            </h3>
            <p className="text-body-sm text-secondary-text">
              {formatKycCategoryLabel(doc.document_category)} • v{doc.version} (
              {doc.original_filename})
            </p>
          </div>
          <button
            type="button"
            aria-label="Close review dialog"
            onClick={onClose}
            className="rounded p-1 text-secondary-text hover:bg-muted"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>

        <form
          onSubmit={(e) => {
            void handleSubmit(e);
          }}
          className="mt-4 flex flex-col gap-3"
        >
          <div className="flex flex-col gap-1">
            <label
              htmlFor="kyc-review-reason"
              className="text-label-sm font-medium text-foreground"
            >
              {mode === "reject"
                ? "Rejection Reason (required, 5–500 characters)"
                : "Approval Note (optional, max 500 characters)"}
            </label>
            <textarea
              id="kyc-review-reason"
              rows={3}
              value={reason}
              disabled={isSubmitting}
              onChange={(e) => setReason(e.target.value)}
              placeholder={
                mode === "reject"
                  ? "Explain why the document was rejected (e.g. blurry scan, expired licence)..."
                  : "Optional verification note..."
              }
              className="w-full rounded border border-input bg-background px-3 py-2 text-body-sm text-foreground"
            />
            <span className="text-label-sm text-secondary-text">
              {reason.trim().length} / 500 characters
            </span>
          </div>

          {validationError ? (
            <div
              role="alert"
              className="flex items-center gap-2 rounded border border-danger/30 bg-danger-container p-2.5 text-body-sm text-danger-on-container"
            >
              <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{validationError}</span>
            </div>
          ) : null}

          <div className="flex justify-end gap-2 pt-1">
            <Button
              type="button"
              variant="secondary"
              size="sm"
              disabled={isSubmitting}
              onClick={onClose}
            >
              Cancel
            </Button>
            <Button
              type="submit"
              variant={mode === "reject" ? "danger" : "default"}
              size="sm"
              disabled={isSubmitting}
            >
              {isSubmitting
                ? "Submitting..."
                : mode === "approve"
                  ? "Confirm Approval"
                  : "Confirm Rejection"}
            </Button>
          </div>
        </form>
      </div>
    </div>
  );
}

interface AdminKycDocumentDetailModalProps {
  documentId: string;
  onClose: () => void;
  onSelectAction: (doc: KycDocumentRead, mode: "approve" | "reject") => void;
}

export function AdminKycDocumentDetailModal({
  documentId,
  onClose,
  onSelectAction,
}: AdminKycDocumentDetailModalProps) {
  const detailQuery = useAdminKycDocumentDetailQuery(documentId, true);
  const [downloadError, setDownloadError] = useState<string | null>(null);
  const [downloadingId, setDownloadingId] = useState<string | null>(null);

  const handleDownload = async (doc: KycDocumentRead, preview: boolean) => {
    setDownloadError(null);
    setDownloadingId(doc.id);
    try {
      const blob = await downloadAdminKycDocumentBlob(doc.id);
      triggerBlobDownload(blob, doc.original_filename, preview);
    } catch (err) {
      setDownloadError(extractApiErrorMessage(err));
    } finally {
      setDownloadingId(null);
    }
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="KYC Document Details and History"
      className="fixed inset-0 z-40 flex items-center justify-center bg-black/50 p-4"
    >
      <div className="max-h-[90vh] w-full max-w-2xl overflow-y-auto rounded-lg border border-border bg-card p-5 shadow-lg">
        <div className="flex items-start justify-between gap-2">
          <div>
            <h3 className="text-title-md font-semibold text-foreground">
              KYC Document Inspection
            </h3>
            <p className="font-mono text-label-sm text-secondary-text">
              {documentId}
            </p>
          </div>
          <button
            type="button"
            aria-label="Close document detail"
            onClick={onClose}
            className="rounded p-1 text-secondary-text hover:bg-muted"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>

        {detailQuery.isLoading ? (
          <p className="py-6 text-body-sm text-secondary-text">
            Loading document metadata and version history...
          </p>
        ) : detailQuery.isError || !detailQuery.data ? (
          <div
            role="alert"
            className="mt-4 flex items-center gap-2 rounded border border-danger/30 bg-danger-container p-3 text-body-sm text-danger-on-container"
          >
            <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span>{extractApiErrorMessage(detailQuery.error)}</span>
          </div>
        ) : (
          <div className="mt-4 flex flex-col gap-4">
            <div className="flex flex-wrap items-center justify-between gap-2 rounded border border-border bg-background p-3">
              <div>
                <p className="text-body-md font-medium text-foreground">
                  {formatKycCategoryLabel(detailQuery.data.document_category)} (v
                  {detailQuery.data.version})
                </p>
                <p className="text-body-sm text-secondary-text">
                  {detailQuery.data.original_filename} •{" "}
                  {detailQuery.data.content_type} •{" "}
                  {formatKycFileSize(detailQuery.data.file_size_bytes)}
                </p>
              </div>
              <Badge variant={kycStatusBadgeVariant(detailQuery.data.status)}>
                {formatKycStatusLabel(detailQuery.data.status)}
              </Badge>
            </div>

            <dl className="grid grid-cols-1 gap-3 rounded border border-border bg-background p-3 text-body-sm sm:grid-cols-2">
              <div>
                <dt className="text-label-sm text-secondary-text">Owner Type</dt>
                <dd className="capitalize text-foreground">
                  {detailQuery.data.owner_type}
                </dd>
              </div>
              <div>
                <dt className="text-label-sm text-secondary-text">Expiry Date</dt>
                <dd className="text-foreground">
                  {detailQuery.data.expires_at ?? "—"}
                </dd>
              </div>
              <div>
                <dt className="text-label-sm text-secondary-text">SHA-256</dt>
                <dd className="truncate font-mono text-label-sm text-foreground">
                  {detailQuery.data.sha256_checksum}
                </dd>
              </div>
              <div>
                <dt className="text-label-sm text-secondary-text">Reviewed At</dt>
                <dd className="text-foreground">
                  {detailQuery.data.reviewed_at
                    ? new Date(detailQuery.data.reviewed_at).toLocaleString()
                    : "Not yet reviewed"}
                </dd>
              </div>
            </dl>

            {detailQuery.data.rejection_reason ? (
              <div
                role="alert"
                className="rounded border border-danger/30 bg-danger-container p-3 text-body-sm text-danger-on-container"
              >
                Rejection reason: {detailQuery.data.rejection_reason}
              </div>
            ) : null}

            {downloadError ? (
              <div
                role="alert"
                className="rounded border border-danger/30 bg-danger-container p-2.5 text-body-sm text-danger-on-container"
              >
                {downloadError}
              </div>
            ) : null}

            <div className="flex flex-wrap items-center gap-2">
              <Button
                type="button"
                variant="secondary"
                size="sm"
                disabled={downloadingId === detailQuery.data.id}
                onClick={() => {
                  void handleDownload(detailQuery.data, true);
                }}
              >
                <ExternalLink className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
                Preview File
              </Button>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                disabled={downloadingId === detailQuery.data.id}
                onClick={() => {
                  void handleDownload(detailQuery.data, false);
                }}
              >
                <Download className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
                Download
              </Button>
              {isDocumentReviewable(detailQuery.data) ? (
                <>
                  <Button
                    type="button"
                    variant="default"
                    size="sm"
                    onClick={() => onSelectAction(detailQuery.data, "approve")}
                  >
                    Approve
                  </Button>
                  <Button
                    type="button"
                    variant="danger"
                    size="sm"
                    onClick={() => onSelectAction(detailQuery.data, "reject")}
                  >
                    Reject
                  </Button>
                </>
              ) : (
                <span className="text-label-sm text-secondary-text">
                  Review actions locked ({formatKycStatusLabel(detailQuery.data.status)}).
                </span>
              )}
            </div>

            <div className="flex flex-col gap-2">
              <h4 className="flex items-center gap-1.5 text-title-sm font-semibold text-foreground">
                <History className="h-4 w-4 text-primary" aria-hidden="true" />
                Version History ({detailQuery.data.history.length})
              </h4>
              <div className="flex flex-col gap-2">
                {detailQuery.data.history.map((item) => (
                  <div
                    key={item.id}
                    className="flex flex-wrap items-center justify-between gap-2 rounded border border-border bg-background p-2.5 text-body-sm"
                  >
                    <div>
                      <span className="font-medium text-foreground">
                        v{item.version} • {item.original_filename}
                      </span>
                      <p className="text-label-sm text-secondary-text">
                        Uploaded {new Date(item.created_at).toLocaleString()}
                        {item.rejection_reason
                          ? ` • Rejected: ${item.rejection_reason}`
                          : ""}
                      </p>
                    </div>
                    <div className="flex items-center gap-2">
                      <Badge variant={kycStatusBadgeVariant(item.status)}>
                        {formatKycStatusLabel(item.status)}
                      </Badge>
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        disabled={downloadingId === item.id}
                        onClick={() => {
                          void handleDownload(item, false);
                        }}
                      >
                        Download
                      </Button>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

interface AdminEntityKycDocumentsCardProps {
  ownerType: "driver" | "vehicle";
  entityId: string;
}

export function AdminEntityKycDocumentsCard({
  ownerType,
  entityId,
}: AdminEntityKycDocumentsCardProps) {
  const [includeHistory, setIncludeHistory] = useState(false);
  const [reviewTarget, setReviewTarget] = useState<{
    doc: KycDocumentRead;
    mode: "approve" | "reject";
  } | null>(null);
  const [inspectDocId, setInspectDocId] = useState<string | null>(null);
  const [feedbackSuccess, setFeedbackSuccess] = useState<string | null>(null);
  const [feedbackError, setFeedbackError] = useState<string | null>(null);
  const [downloadingId, setDownloadingId] = useState<string | null>(null);

  const driverQuery = useAdminDriverKycDocumentsQuery(
    entityId,
    includeHistory,
    ownerType === "driver",
  );
  const vehicleQuery = useAdminVehicleKycDocumentsQuery(
    entityId,
    includeHistory,
    ownerType === "vehicle",
  );
  const activeQuery = ownerType === "driver" ? driverQuery : vehicleQuery;
  const docs = activeQuery.data?.items ?? [];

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
    <Card>
      <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2">
        <CardTitle className="flex items-center gap-2">
          <FileText className="h-5 w-5 text-primary" aria-hidden="true" />
          KYC Documents (Independent Review)
        </CardTitle>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          onClick={() => setIncludeHistory((prev) => !prev)}
        >
          <History className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
          {includeHistory ? "Hide Superseded" : "Show History"}
        </Button>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        {feedbackSuccess ? (
          <div
            role="status"
            className="flex items-center gap-2 rounded border border-success/30 bg-success-container p-2.5 text-body-sm text-success-on-container"
          >
            <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span>{feedbackSuccess}</span>
          </div>
        ) : null}

        {feedbackError ? (
          <div
            role="alert"
            className="flex items-center gap-2 rounded border border-danger/30 bg-danger-container p-2.5 text-body-sm text-danger-on-container"
          >
            <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span>{feedbackError}</span>
          </div>
        ) : null}

        {activeQuery.isLoading ? (
          <p className="text-body-sm text-secondary-text">Loading KYC documents...</p>
        ) : activeQuery.isError ? (
          <p className="text-body-sm text-danger">
            {extractApiErrorMessage(activeQuery.error)}
          </p>
        ) : docs.length === 0 ? (
          <p className="text-body-sm text-secondary-text">
            No KYC documents uploaded yet.
          </p>
        ) : (
          <div className="flex flex-col gap-2.5">
            {docs.map((doc) => (
              <div
                key={doc.id}
                className="flex flex-col gap-2 rounded border border-border bg-background p-3 text-body-sm"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <p className="font-medium text-foreground">
                      {formatKycCategoryLabel(doc.document_category)} • v{doc.version}
                    </p>
                    <p className="text-label-sm text-secondary-text">
                      {doc.original_filename} • {formatKycFileSize(doc.file_size_bytes)}
                      {doc.expires_at ? ` • Expires ${doc.expires_at}` : ""}
                    </p>
                  </div>
                  <Badge variant={kycStatusBadgeVariant(doc.status)}>
                    {formatKycStatusLabel(doc.status)}
                  </Badge>
                </div>

                {doc.rejection_reason ? (
                  <p className="text-label-sm text-danger">
                    Rejection reason: {doc.rejection_reason}
                  </p>
                ) : null}

                <div className="flex flex-wrap items-center gap-2">
                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    disabled={downloadingId === doc.id}
                    onClick={() => {
                      void handleDownload(doc, true);
                    }}
                  >
                    <ExternalLink className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
                    Preview
                  </Button>
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    onClick={() => setInspectDocId(doc.id)}
                  >
                    History &amp; Details
                  </Button>
                  {isDocumentReviewable(doc) ? (
                    <>
                      <Button
                        type="button"
                        variant="default"
                        size="sm"
                        onClick={() => {
                          setFeedbackSuccess(null);
                          setFeedbackError(null);
                          setReviewTarget({ doc, mode: "approve" });
                        }}
                      >
                        Approve Document
                      </Button>
                      <Button
                        type="button"
                        variant="danger"
                        size="sm"
                        onClick={() => {
                          setFeedbackSuccess(null);
                          setFeedbackError(null);
                          setReviewTarget({ doc, mode: "reject" });
                        }}
                      >
                        Reject Document
                      </Button>
                    </>
                  ) : null}
                </div>
              </div>
            ))}
          </div>
        )}
      </CardContent>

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
    </Card>
  );
}
