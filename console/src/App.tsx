import { Route, Routes } from "react-router";
import { Layout } from "./components/Layout";
import { BuyerTenders, Buyers } from "./pages/Buyers";
import { SupplierDetail, Suppliers } from "./pages/Suppliers";
import { Review } from "./pages/Review";
import { TenderDetail, Tenders } from "./pages/Tenders";
import { Watch } from "./pages/Watch";

export function App() {
  return (
    <Layout>
      <Routes>
        <Route path="/" element={<Buyers />} />
        <Route path="/buyers/:id" element={<BuyerTenders />} />
        <Route path="/tenders" element={<Tenders />} />
        <Route path="/tenders/:ocid" element={<TenderDetail />} />
        <Route path="/suppliers" element={<Suppliers />} />
        <Route path="/suppliers/:id" element={<SupplierDetail />} />
        <Route path="/review/:token" element={<Review />} />
        <Route path="/watch" element={<Watch />} />
        <Route path="*" element={<p>Page not found.</p>} />
      </Routes>
    </Layout>
  );
}
