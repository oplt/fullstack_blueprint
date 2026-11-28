import { useCallback, useMemo, useState, type PropsWithChildren } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { logout as logoutRequest, me, type AuthUser } from "@/features/identity/authApi";
import { ApiError, bumpAuthGeneration } from "@/lib/api";
import { clearUserSessionCache, queryKeys, resetUserSessionCache } from "../../lib/queryKeys";
import { QUERY_STALE_TIMES } from "../../lib/queryTiming";
import { AuthContext, type AuthStatus } from "./authContext";

export function AuthProvider({ children }: PropsWithChildren) {
    const queryClient = useQueryClient();
    const [signedOut, setSignedOut] = useState(false);
    const {
        data: currentUser = null,
        isPending,
        isError,
        refetch,
    } = useQuery<AuthUser | null>({
        queryKey: queryKeys.auth.me,
        queryFn: async ({ signal }) => {
            try {
                return await me({ signal });
            } catch (error) {
                if (error instanceof ApiError && error.status === 401) return null;
                throw error;
            }
        },
        enabled: !signedOut,
        retry: false,
        retryOnMount: false,
        refetchOnWindowFocus: false,
        staleTime: QUERY_STALE_TIMES.userProfile,
    });

    const visibleUser = signedOut ? null : currentUser;
    const isAuthenticated = visibleUser !== null;
    const authStatus: AuthStatus = signedOut
        ? "anonymous"
        : isPending
          ? "initializing"
          : isError
            ? "unavailable"
            : isAuthenticated
              ? "authenticated"
              : "anonymous";
    const isReady = authStatus === "authenticated" || authStatus === "anonymous";

    const logout = useCallback(async () => {
        setSignedOut(true);
        bumpAuthGeneration();
        try {
            await logoutRequest();
        } finally {
            // Never retain identity-scoped data when a logout request fails.
            // The server cookie may require a later retry, but this browser
            // must immediately stop rendering the previous user's records.
            await clearUserSessionCache(queryClient);
            queryClient.setQueryData(queryKeys.auth.me, null);
        }
    }, [queryClient]);

    const setAuthenticated = useCallback(
        (user: AuthUser) => {
            // A sign-in can happen without a full page reload. Drop records that
            // were fetched for the previous identity before publishing the new one.
            bumpAuthGeneration();
            resetUserSessionCache(queryClient);
            setSignedOut(false);
            queryClient.setQueryData(queryKeys.auth.me, user);
        },
        [queryClient],
    );

    const retryAuth = useCallback(async () => {
        await refetch();
    }, [refetch]);

    const value = useMemo(
        () => ({
            isReady,
            authStatus,
            isAuthenticated,
            isAdmin: visibleUser?.is_admin ?? false,
            isMfaEnabled: visibleUser?.mfa_enabled ?? false,
            currentUser: visibleUser,
            logout,
            setAuthenticated,
            retryAuth,
        }),
        [isReady, authStatus, isAuthenticated, visibleUser, logout, setAuthenticated, retryAuth],
    );

    return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}
