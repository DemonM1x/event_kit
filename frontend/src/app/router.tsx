import { Route, Routes } from 'react-router';
import { PublicLayout } from './layouts/PublicLayout';
import { HomePage } from '@/pages/HomePage';
import { NotFoundPage } from '@/pages/NotFoundPage';
import { LoginPage } from '@/pages/LoginPage';
import { RegisterPage } from '@/pages/RegisterPage';
import { ProfilePage } from '@/pages/ProfilePage';
import { DashboardPage } from '@/pages/DashboardPage';
import { VenuesPage } from '@/pages/VenuesPage';
import { OffersPage } from '@/pages/OffersPage';
import { VenueDetailPage } from '@/pages/VenueDetailPage';
import { OfferDetailPage } from '@/pages/OfferDetailPage';
import { EventsPage } from '@/pages/EventsPage';
import { EventCreatePage } from '@/pages/EventCreatePage';
import { EventDetailPage } from '@/pages/EventDetailPage';
import { EventEditPage } from '@/pages/EventEditPage';
import {
  VenueCandidatesPage,
  RecommendationsPage,
  RecommendationRunPage,
} from '@/features/recommendations/RecommendationPages';
import {
  CustomerInquiriesPage,
  CustomerInquiryPage,
  SellerInquiriesPage,
  SellerInquiryPage,
  InquiryCreatePage,
} from '@/features/inquiries/InquiryPages';
import { FavoritesPage } from '@/pages/FavoritesPage';
import { GuestOnly, RequireAuth } from '@/features/auth/components/Guards';

import {
  SellerCompanyPage,
  SellerListingsPage,
  SellerListingPage,
} from '@/features/seller/SellerPages';

export function AppRoutes() {
  return (
    <Routes>
      <Route element={<PublicLayout />}>
        <Route index element={<HomePage />} />
        <Route path="venues" element={<VenuesPage />} />
        <Route path="venues/:id" element={<VenueDetailPage />} />
        <Route path="offers" element={<OffersPage />} />
        <Route path="offers/:id" element={<OfferDetailPage />} />
        <Route element={<GuestOnly />}>
          <Route path="login" element={<LoginPage />} />
          <Route path="register" element={<RegisterPage />} />
        </Route>
        <Route element={<RequireAuth />}>
          <Route path="profile" element={<ProfilePage />} />
        </Route>
        <Route element={<RequireAuth role="customer" />}>
          <Route path="customer" element={<DashboardPage />} />
          <Route path="customer/inquiries" element={<CustomerInquiriesPage />} />
          <Route path="customer/inquiries/:id" element={<CustomerInquiryPage />} />
          <Route
            path="customer/events/:id/recommendations/:runId/bundles/:bundleId/inquiry"
            element={<InquiryCreatePage />}
          />
          <Route path="customer/favorites" element={<FavoritesPage />} />
          <Route path="customer/events" element={<EventsPage />} />
          <Route path="customer/events/new" element={<EventCreatePage />} />
          <Route path="customer/events/:id" element={<EventDetailPage />} />
          <Route path="customer/events/:id/edit" element={<EventEditPage />} />
          <Route path="customer/events/:id/venues" element={<VenueCandidatesPage />} />
          <Route path="customer/events/:id/recommendations" element={<RecommendationsPage />} />
          <Route
            path="customer/events/:id/recommendations/:runId"
            element={<RecommendationRunPage />}
          />
        </Route>
        <Route element={<RequireAuth role="seller" />}>
          <Route path="seller" element={<DashboardPage />} />
          <Route path="seller/inquiries" element={<SellerInquiriesPage />} />
          <Route path="seller/inquiries/:id" element={<SellerInquiryPage />} />
          <Route path="seller/company" element={<SellerCompanyPage />} />
          <Route path="seller/venues" element={<SellerListingsPage kind="venues" />} />
          <Route path="seller/venues/new" element={<SellerListingPage kind="venues" create />} />
          <Route path="seller/venues/:id" element={<SellerListingPage kind="venues" />} />
          <Route path="seller/offers" element={<SellerListingsPage kind="offers" />} />
          <Route path="seller/offers/new" element={<SellerListingPage kind="offers" create />} />
          <Route path="seller/offers/:id" element={<SellerListingPage kind="offers" />} />
        </Route>
        <Route path="*" element={<NotFoundPage />} />
      </Route>
    </Routes>
  );
}
