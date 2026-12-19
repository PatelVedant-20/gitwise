import type { Metadata } from "next";
import { Container } from "@/components/layout/container";
import { Dashboard } from "@/components/repos/dashboard";

export const metadata: Metadata = { title: "Repositories" };

export default function ReposPage() {
  return (
    <Container className="py-12 sm:py-16">
      <Dashboard />
    </Container>
  );
}
