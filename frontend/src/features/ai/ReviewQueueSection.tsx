import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { FormGrid } from "@/components/ui/FormGrid";
import { Skeleton } from "@/components/ui/skeleton";
import { CircleCheck } from "lucide-react";
import { EmptyState } from "../../components/Feedback";
import { ActionBar } from "../../components/PageLayout";
import { QueryErrorAlert } from "../../components/ui/QueryBoundary";
import { PaginationControls } from "@/components/ui/pagination";
import type { AiStudioModel } from "./useAiStudioView";

type Props = { model: AiStudioModel };

export function ReviewQueueSection({ model }: Props) {
    const {
        reviewsIsError,
        reviewsError,
        refetchReviews,
        reviewsLoading,
        reviews,
        reviewNotesById,
        setReviewNotesById,
        correctionsById,
        setCorrectionsById,
        decideReviewMutation,
    } = model;

    return (
        <section className="flex min-w-0 flex-col gap-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-base/6 font-semibold">Review queue</h3>
                <Badge variant="secondary">{model.reviewsPage?.total ?? reviews.length}</Badge>
            </div>
            {reviewsIsError && (
                <QueryErrorAlert
                    error={reviewsError}
                    fallback="Failed to load review queue."
                    onRetry={() => void refetchReviews()}
                />
            )}
            {reviewsLoading ? (
                <div className="flex flex-col gap-2">
                    {Array.from({ length: 2 }).map((_, index) => (
                        <Skeleton key={index} className="h-32 w-full" />
                    ))}
                </div>
            ) : reviews.length > 0 ? (
                <div className="flex flex-col gap-2">
                    {reviews.map((review) => (
                        <div
                            key={review.id}
                            className="flex min-w-0 flex-col gap-3 rounded-md border border-border p-3"
                        >
                            <div className="flex flex-wrap items-start justify-between gap-2">
                                <p className="min-w-0 break-words text-sm/5 font-medium">
                                    Run {review.run_id.slice(0, 8)}
                                </p>
                                <Badge variant="outline">{review.status}</Badge>
                            </div>
                            <FormGrid columns="2">
                                <FormField
                                    label="Reviewer notes"
                                    value={reviewNotesById[review.id] ?? ""}
                                    onChange={(event) =>
                                        setReviewNotesById((current) => ({
                                            ...current,
                                            [review.id]: event.currentTarget.value,
                                        }))
                                    }
                                />
                                <FormField
                                    label="Corrected output"
                                    value={correctionsById[review.id] ?? ""}
                                    onChange={(event) =>
                                        setCorrectionsById((current) => ({
                                            ...current,
                                            [review.id]: event.currentTarget.value,
                                        }))
                                    }
                                    as="textarea"
                                    rows={3}
                                />
                            </FormGrid>
                            <ActionBar align="start">
                                <Button
                                    variant="outline"
                                    onClick={() =>
                                        decideReviewMutation.mutate({
                                            reviewId: review.id,
                                            status: "approved",
                                            reviewer_notes: reviewNotesById[review.id],
                                            corrected_output: correctionsById[review.id],
                                        })
                                    }
                                    type="button"
                                >
                                    Approve
                                </Button>
                                <Button
                                    variant="outline"
                                    onClick={() =>
                                        decideReviewMutation.mutate({
                                            reviewId: review.id,
                                            status: "changes_requested",
                                            reviewer_notes: reviewNotesById[review.id],
                                            corrected_output: correctionsById[review.id],
                                        })
                                    }
                                    type="button"
                                >
                                    Request changes
                                </Button>
                                <Button
                                    variant="outline"
                                    onClick={() =>
                                        decideReviewMutation.mutate({
                                            reviewId: review.id,
                                            status: "rejected",
                                            reviewer_notes: reviewNotesById[review.id],
                                        })
                                    }
                                    type="button"
                                >
                                    Reject
                                </Button>
                            </ActionBar>
                        </div>
                    ))}
                </div>
            ) : (
                <EmptyState
                    icon={<CircleCheck />}
                    title="No reviews queued"
                    description="Review requests created from runs will appear here."
                />
            )}
            {model.reviewsPage && model.reviewsPage.total > model.reviewsPage.limit && (
                <PaginationControls
                    count={model.reviewsPage.total}
                    page={model.reviewPage}
                    rowsPerPage={model.reviewsPage.limit}
                    onPageChange={model.setReviewPage}
                />
            )}
        </section>
    );
}
