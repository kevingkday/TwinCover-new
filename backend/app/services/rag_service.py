import logging
import re
from typing import List, Dict, Any, Optional
import chromadb
from chromadb.config import Settings as ChromaSettings

from app.core.config import settings
from app.services.ollama_client import ollama_client
from app.schemas.schemas import RagSourceChunk

logger = logging.getLogger(__name__)


class RagService:
    """
    Client-isolated RAG service powered by persistent ChromaDB.
    Strictly isolates vector spaces per client: collection name = client_{client_id}.
    """

    def __init__(self):
        self.persist_directory = settings.CHROMA_PERSIST_DIRECTORY
        self._client = None

    @property
    def client(self):
        if self._client is None:
            self._client = chromadb.PersistentClient(
                path=self.persist_directory,
                settings=ChromaSettings(anonymized_telemetry=False)
            )
        return self._client

    def _get_collection_name(self, client_id: int) -> str:
        return f"client_{client_id}"

    def get_or_create_client_collection(self, client_id: int):
        collection_name = self._get_collection_name(client_id)
        return self.client.get_or_create_collection(
            name=collection_name,
            metadata={"client_id": client_id, "hnsw:space": "cosine"}
        )

    def chunk_policy_text(self, text: str, policy_id: int, client_id: int, filename: str) -> List[Dict[str, Any]]:
        """
        Segment policy text into logical sections based on markdown headings and paragraphs.
        """
        chunks = []
        sections = re.split(r"(^#{1,3}\s+[^\n]+)", text, flags=re.MULTILINE)

        current_heading = "General Policy Schedule"
        buffer = ""
        chunk_idx = 0

        for part in sections:
            part = part.strip()
            if not part:
                continue

            if part.startswith("#"):
                # Flush previous buffer
                if buffer:
                    chunks.append({
                        "id": f"p{policy_id}_c{chunk_idx}",
                        "text": buffer.strip(),
                        "metadata": {
                            "policy_id": policy_id,
                            "client_id": client_id,
                            "filename": filename,
                            "section_title": current_heading,
                            "chunk_index": chunk_idx
                        }
                    })
                    chunk_idx += 1
                    buffer = ""
                current_heading = part.lstrip("#").strip()
            else:
                # If part is very large, split into 1000 char windows
                if len(part) > 1200:
                    sub_paras = part.split("\n\n")
                    for p in sub_paras:
                        if len(buffer) + len(p) > 1000:
                            if buffer:
                                chunks.append({
                                    "id": f"p{policy_id}_c{chunk_idx}",
                                    "text": buffer.strip(),
                                    "metadata": {
                                        "policy_id": policy_id,
                                        "client_id": client_id,
                                        "filename": filename,
                                        "section_title": current_heading,
                                        "chunk_index": chunk_idx
                                    }
                                })
                                chunk_idx += 1
                                buffer = p
                        else:
                            buffer = (buffer + "\n\n" + p).strip()
                else:
                    buffer = (buffer + "\n\n" + part).strip()

        if buffer:
            chunks.append({
                "id": f"p{policy_id}_c{chunk_idx}",
                "text": buffer.strip(),
                "metadata": {
                    "policy_id": policy_id,
                    "client_id": client_id,
                    "filename": filename,
                    "section_title": current_heading,
                    "chunk_index": chunk_idx
                }
            })

        return chunks

    async def index_policy(self, client_id: int, policy_id: int, filename: str, raw_text: str):
        """
        Index policy text chunks into the client's isolated Chroma collection.
        """
        collection = self.get_or_create_client_collection(client_id)
        chunks = self.chunk_policy_text(raw_text, policy_id, client_id, filename)

        if not chunks:
            logger.warning(f"No chunks created for policy {policy_id}")
            return

        ids = [c["id"] for c in chunks]
        documents = [c["text"] for c in chunks]
        metadatas = [c["metadata"] for c in chunks]

        # Check if Ollama embeddings are accessible
        test_embed = await ollama_client.get_embedding("test")
        if test_embed:
            embeddings = []
            for doc in documents:
                emb = await ollama_client.get_embedding(doc[:2000])
                embeddings.append(emb or test_embed)
            collection.upsert(ids=ids, documents=documents, embeddings=embeddings, metadatas=metadatas)
        else:
            # Let ChromaDB use default sentence-transformers or text search
            collection.upsert(ids=ids, documents=documents, metadatas=metadatas)

        logger.info(f"Indexed {len(chunks)} chunks into client_{client_id} collection for {filename}")

    async def index_artifact(
        self,
        client_id: int,
        artifact_id: int,
        filename: str,
        raw_text: str,
        section_title: str = "Inbound Email Evidence",
        thread_key: Optional[str] = None,
    ):
        """
        Index an EvidenceArtifact (such as an email_thread or attachment) into the client's
        isolated ChromaDB collection (`client_{client_id}`) using `nomic-embed-text`.
        When `thread_key` is provided (consolidated email thread), supersedes any prior
        RAG chunks for that thread so long email chains never duplicate tokens in ChromaDB.
        """
        text = (raw_text or "").strip()
        if not text:
            return
        collection = self.get_or_create_client_collection(client_id)
        chunks = self.chunk_policy_text(text, policy_id=0, client_id=client_id, filename=filename)
        if not chunks:
            return

        # Purge superseded chunks for this thread or artifact before upserting latest content
        try:
            if thread_key:
                collection.delete(where={"thread_key": str(thread_key)})
            collection.delete(where={"artifact_id": int(artifact_id)})
        except Exception as del_exc:
            logger.debug(f"ChromaDB pre-upsert cleanup skipped for art_{artifact_id}: {del_exc}")

        id_prefix = f"thread_{thread_key}" if thread_key else f"art{artifact_id}"
        ids = [f"{id_prefix}_c{idx}" for idx in range(len(chunks))]
        documents = [c["text"] for c in chunks]
        metadatas = [
            {
                "policy_id": 0,
                "artifact_id": int(artifact_id),
                "client_id": int(client_id),
                "filename": filename,
                "section_title": section_title,
                "chunk_index": idx,
                **({"thread_key": str(thread_key)} if thread_key else {}),
            }
            for idx in range(len(chunks))
        ]

        test_embed = await ollama_client.get_embedding("test")
        if test_embed:
            embeddings = []
            for doc in documents:
                emb = await ollama_client.get_embedding(doc[:2000])
                embeddings.append(emb or test_embed)
            collection.upsert(ids=ids, documents=documents, embeddings=embeddings, metadatas=metadatas)
        else:
            collection.upsert(ids=ids, documents=documents, metadatas=metadatas)

        logger.info(
            f"Indexed {len(chunks)} evidence chunks into client_{client_id} "
            f"for {'thread_' + str(thread_key) if thread_key else 'art_' + str(artifact_id)}"
        )

    async def query(self, client_id: int, query_text: str, top_k: int = 4) -> Dict[str, Any]:
        """
        Query strictly within client_{client_id} collection and generate an insurance answer.
        """
        collection_name = self._get_collection_name(client_id)
        try:
            collection = self.client.get_collection(name=collection_name)
        except Exception:
            return {
                "query": query_text,
                "client_id": client_id,
                "answer": "No policy documents have been uploaded for this client yet. Please upload a policy schedule to ask questions.",
                "sources": [],
                "model_used": "system"
            }

        count = collection.count()
        if count == 0:
            return {
                "query": query_text,
                "client_id": client_id,
                "answer": "No indexed sections found for this client.",
                "sources": [],
                "model_used": "system"
            }

        k = min(top_k, count)
        query_embed = await ollama_client.get_embedding(query_text)

        if query_embed:
            results = collection.query(query_embeddings=[query_embed], n_results=k)
        else:
            results = collection.query(query_texts=[query_text], n_results=k)

        source_chunks: List[RagSourceChunk] = []
        context_blocks: List[str] = []

        if results and "documents" in results and results["documents"]:
            docs = results["documents"][0]
            metas = results["metadatas"][0] if "metadatas" in results and results["metadatas"] else []
            distances = results["distances"][0] if "distances" in results and results["distances"] else []

            for i, doc in enumerate(docs):
                meta = metas[i] if i < len(metas) else {}
                dist = distances[i] if i < len(distances) else None
                # Cosine distance to similarity score
                score = round(1.0 - (dist if dist is not None else 0.5), 3) if dist is not None else 0.85

                chunk_obj = RagSourceChunk(
                    policy_id=meta.get("policy_id", 0),
                    filename=meta.get("filename", "Policy Document"),
                    section_title=meta.get("section_title", "General"),
                    chunk_index=meta.get("chunk_index", i),
                    content=doc,
                    score=score
                )
                source_chunks.append(chunk_obj)
                context_blocks.append(f"--- Section: {chunk_obj.section_title} (Policy: {chunk_obj.filename}) ---\n{doc}")

        context_str = "\n\n".join(context_blocks)

        # Synthesize answer using Ollama LLM
        prompt = f"""
You are an insurance policy assistant assisting a commercial broker.
Answer the user's question accurately based STRICTLY on the policy excerpts provided below.
If the excerpts do not contain the answer, say "Based on the uploaded policy documents, this information is not explicitly specified."
Cite the section or schedule name where applicable. Be concise, precise, and professional.

User Question: {query_text}

Policy Excerpts:
\"\"\"
{context_str}
\"\"\"
"""
        system = "You are a specialized commercial insurance policy analyst. Answer with clarity and cite specific sections."
        llm_answer = await ollama_client.generate(prompt=prompt, system=system, timeout=45.0)

        if not llm_answer:
            # Fallback direct answer generation from top chunk
            if source_chunks:
                top = source_chunks[0]
                llm_answer = f"Relevant clause found in **{top.section_title}** ({top.filename}):\n\n> {top.content[:350]}..."
            else:
                llm_answer = "No matching policy terms found for this query."

        return {
            "query": query_text,
            "client_id": client_id,
            "answer": llm_answer.strip(),
            "sources": source_chunks,
            "model_used": settings.LLM_MODEL if llm_answer else "fallback_retrieval"
        }

    # ==========================================================================
    # Shared Carrier Knowledge Base (strictly isolated from client_{id} spaces)
    # ==========================================================================

    def get_or_create_carrier_collection(self):
        return self.client.get_or_create_collection(
            name="carrier_knowledge",
            metadata={"scope": "carrier_knowledge", "hnsw:space": "cosine"},
        )

    async def index_carrier_wording(
        self,
        carrier_id: int,
        carrier_name: str,
        wording_id: int,
        title: str,
        raw_text: str,
        form_code: Optional[str] = None,
        product_id: Optional[int] = None,
        product_name: Optional[str] = None,
        source_url: Optional[str] = None,
        use_ollama_embeddings: bool = True,
    ) -> int:
        """Index a carrier policy wording/endorsement into the shared `carrier_knowledge` collection."""
        text = (raw_text or "").strip()
        if not text:
            return 0
        collection = self.get_or_create_carrier_collection()
        chunks = self.chunk_policy_text(text, policy_id=wording_id, client_id=0, filename=title)
        if not chunks:
            return 0

        ids = [f"cw_{wording_id}_c{idx}" for idx in range(len(chunks))]
        documents = [c["text"] for c in chunks]
        metadatas = [
            {
                "doc_kind": "wording",
                "carrier_id": int(carrier_id),
                "carrier_name": str(carrier_name or ""),
                "product_id": int(product_id) if product_id is not None else 0,
                "product_name": str(product_name or ""),
                "wording_id": int(wording_id),
                "form_code": str(form_code or ""),
                "title": str(title or ""),
                "section_title": str(c["metadata"].get("section_title") or "Policy Wording"),
                "source_url": str(source_url or ""),
                "chunk_index": idx,
            }
            for idx, c in enumerate(chunks)
        ]

        test_embed = await ollama_client.get_embedding("test") if use_ollama_embeddings else None
        if test_embed:
            embeddings = []
            for doc in documents:
                emb = await ollama_client.get_embedding(doc[:2000])
                embeddings.append(emb or test_embed)
            collection.upsert(ids=ids, documents=documents, embeddings=embeddings, metadatas=metadatas)
        else:
            collection.upsert(ids=ids, documents=documents, metadatas=metadatas)

        logger.info(f"Indexed {len(chunks)} chunks into carrier_knowledge for wording {wording_id} ({title})")
        return len(chunks)

    async def index_carrier_product_profile(
        self,
        carrier_id: int,
        carrier_name: str,
        product_id: int,
        product_name: str,
        overview_text: str,
        target_risks: Optional[List[str]] = None,
        excluded_territories: Optional[str] = None,
        submission_emails: Optional[List[str]] = None,
        underwriters: Optional[List[Dict[str, Any]]] = None,
        source_url: Optional[str] = None,
        use_ollama_embeddings: bool = True,
    ) -> int:
        """Index a carrier product's appetite, submission emails, and underwriter contacts into `carrier_knowledge`."""
        parts = [f"# {carrier_name} — {product_name}"]
        if overview_text:
            parts.append(overview_text.strip())
        if target_risks:
            parts.append("## Target Risks & Occupancies\n" + "\n".join(f"- {r}" for r in target_risks))
        if excluded_territories:
            parts.append(f"## Territorial Restrictions\n{excluded_territories}")
        if submission_emails:
            parts.append("## Submission & Processing Emails\n" + "\n".join(f"- {e}" for e in submission_emails))
        if underwriters:
            uw_lines = []
            for uw in underwriters:
                line = uw.get("name", "")
                extras = [uw.get("title"), uw.get("email"), uw.get("phone"), uw.get("office")]
                extras = [str(x).strip() for x in extras if x]
                if extras:
                    line += " (" + " | ".join(extras) + ")"
                if line.strip():
                    uw_lines.append(f"- {line}")
            if uw_lines:
                parts.append("## Underwriter Contacts\n" + "\n".join(uw_lines))

        full_text = "\n\n".join(parts).strip()
        if not full_text:
            return 0

        collection = self.get_or_create_carrier_collection()
        chunks = self.chunk_policy_text(full_text, policy_id=product_id, client_id=0, filename=product_name)
        if not chunks:
            return 0

        ids = [f"cp_{product_id}_c{idx}" for idx in range(len(chunks))]
        documents = [c["text"] for c in chunks]
        metadatas = [
            {
                "doc_kind": "product_profile",
                "carrier_id": int(carrier_id),
                "carrier_name": str(carrier_name or ""),
                "product_id": int(product_id),
                "product_name": str(product_name or ""),
                "wording_id": 0,
                "form_code": "",
                "title": f"{carrier_name} — {product_name} (Product Profile)",
                "section_title": str(c["metadata"].get("section_title") or "Product Overview"),
                "source_url": str(source_url or ""),
                "chunk_index": idx,
            }
            for idx, c in enumerate(chunks)
        ]

        test_embed = await ollama_client.get_embedding("test") if use_ollama_embeddings else None
        if test_embed:
            embeddings = []
            for doc in documents:
                emb = await ollama_client.get_embedding(doc[:2000])
                embeddings.append(emb or test_embed)
            collection.upsert(ids=ids, documents=documents, embeddings=embeddings, metadatas=metadatas)
        else:
            collection.upsert(ids=ids, documents=documents, metadatas=metadatas)

        return len(chunks)

    async def query_carrier_knowledge(
        self,
        question: str,
        carrier_id: Optional[int] = None,
        product_id: Optional[int] = None,
        top_k: int = 6,
    ) -> Dict[str, Any]:
        """Answer broker coverage, appetite, and underwriter questions using the `carrier_knowledge` collection."""
        try:
            collection = self.client.get_collection(name="carrier_knowledge")
        except Exception:
            return {
                "question": question,
                "answer": "No carrier wordings or product profiles have been indexed yet.",
                "citations": [],
                "model_used": "system",
            }

        count = collection.count()
        if count == 0:
            return {
                "question": question,
                "answer": "The carrier knowledge base is currently empty.",
                "citations": [],
                "model_used": "system",
            }

        where_filter = None
        clauses = []
        if carrier_id is not None:
            clauses.append({"carrier_id": int(carrier_id)})
        if product_id is not None:
            clauses.append({"product_id": int(product_id)})
        if len(clauses) == 1:
            where_filter = clauses[0]
        elif len(clauses) > 1:
            where_filter = {"$and": clauses}

        k = min(max(1, top_k), count)
        query_embed = await ollama_client.get_embedding(question)

        query_kwargs: Dict[str, Any] = {"n_results": k}
        if where_filter:
            query_kwargs["where"] = where_filter

        try:
            if query_embed:
                results = collection.query(query_embeddings=[query_embed], **query_kwargs)
            else:
                results = collection.query(query_texts=[question], **query_kwargs)
        except Exception as exc:
            logger.warning(f"Carrier knowledge vector query failed (falling back to text query): {exc}")
            try:
                results = collection.query(query_texts=[question], **query_kwargs)
            except Exception:
                results = {}

        citations: List[Dict[str, Any]] = []
        context_blocks: List[str] = []

        if results and results.get("documents") and results["documents"][0]:
            docs = results["documents"][0]
            metas = results["metadatas"][0] if results.get("metadatas") else []
            distances = results["distances"][0] if results.get("distances") else []

            for i, doc in enumerate(docs):
                meta = metas[i] if i < len(metas) else {}
                dist = distances[i] if i < len(distances) else None
                score = round(1.0 - (dist if dist is not None else 0.5), 3) if dist is not None else 0.85

                form_code = meta.get("form_code") or None
                title = meta.get("title") or "Carrier Document"
                carrier_name = meta.get("carrier_name") or "Carrier"
                product_name = meta.get("product_name") or None
                section_title = meta.get("section_title") or "General"
                wording_id = meta.get("wording_id") or None
                prod_id = meta.get("product_id") or None

                citations.append({
                    "wording_id": wording_id if wording_id else None,
                    "product_id": prod_id if prod_id else None,
                    "carrier_name": carrier_name,
                    "product_name": product_name,
                    "form_code": form_code,
                    "title": title,
                    "section_title": section_title,
                    "excerpt": doc[:600],
                    "score": score,
                    "source_url": meta.get("source_url") or None,
                })
                header = f"{carrier_name}"
                if product_name:
                    header += f" | {product_name}"
                if form_code:
                    header += f" | Form {form_code}"
                context_blocks.append(f"--- {header} — {title} ({section_title}) ---\n{doc}")

        if not citations:
            return {
                "question": question,
                "answer": "No matching carrier wordings or product details were found for that filter.",
                "citations": [],
                "model_used": "system",
            }

        context_str = "\n\n".join(context_blocks)
        prompt = f"""
You are a commercial insurance underwriting and coverage specialist assisting a broker.
Answer the broker's question accurately based STRICTLY on the carrier product profiles and policy wording excerpts below.
Always cite the specific carrier name, form code (e.g., Form #GPCBF001, GPSBU), or product name when answering.
If the excerpts do not explicitly confirm a coverage or exclusion, say so clearly and recommend confirming with the listed underwriter.

Broker Question: {question}

Carrier Knowledge Excerpts:
\"\"\"
{context_str}
\"\"\"
"""
        system = "You are a commercial insurance coverage specialist. Be concise, accurate, and cite exact form codes and contacts."
        llm_answer = await ollama_client.generate(prompt=prompt, system=system, timeout=45.0)

        if not llm_answer:
            top = citations[0]
            code_str = f" (Form {top['form_code']})" if top.get("form_code") else ""
            llm_answer = (
                f"Top matching excerpt from **{top['carrier_name']} — {top['title']}{code_str}**:\n\n"
                f"> {top['excerpt'][:400]}..."
            )
            model_used = "fallback_retrieval"
        else:
            model_used = settings.LLM_MODEL

        return {
            "question": question,
            "answer": llm_answer.strip(),
            "citations": citations,
            "model_used": model_used,
        }


rag_service = RagService()
