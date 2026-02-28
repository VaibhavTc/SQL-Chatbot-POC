import React, { useState, useEffect } from 'react'

export default function App() {
  const [question, setQuestion] = useState('')
  const [loading, setLoading] = useState(false)
  const [result, setResult] = useState(null)
  const [error, setError] = useState(null)

  // configure API URL via Vite env var VITE_API_URL or fallback
  const API_ENDPOINT = (import.meta.env.VITE_API_URL || 'http://localhost:8000') + '/query'

  async function ask() {
    setError(null)
    if (!question.trim()) return alert('Please enter a question')
    setLoading(true)
    setResult(null)
    try {
      const res = await fetch(API_ENDPOINT, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ question: question.trim() })
      })

      if (!res.ok) {
        const txt = await res.text()
        throw new Error(`Server error ${res.status}: ${txt}`)
      }

      const data = await res.json()
      setResult(data)
    } catch (e) {
      setError(e.message || String(e))
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    const onKey = (e) => {
      if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
        if (!loading) ask()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [question, loading])

  return (
    <div className="page">
      <div className="container">
        <h1>SQL Chatbot</h1>
        <p className="muted">Ask questions about the database.</p>

        <div className="card">
          <label>Question</label>
          <textarea value={question} onChange={(e) => setQuestion(e.target.value)} placeholder="e.g. Which state is the highest producer of rice?" />
          <div className="actions">
            <button onClick={ask} disabled={loading}>{loading ? 'Processing...' : 'Ask'}</button>
            {loading && <div className="spinner" />}
            <button className="secondary" onClick={() => setQuestion('Which state is the highest producer of rice?')}>Example</button>
          </div>
        </div>

        {error && <div className="card error">Error: {error}</div>}

        {result && (
          <div className="card result">
            <h3>Answer</h3>
            <pre className="final">{result.final_answer}</pre>

            <h4>LLM responses</h4>
            <pre>{(result.llm_responses && result.llm_responses.length) ? result.llm_responses.join('\n---\n') : '—'}</pre>

            <h4>SQL queries</h4>
            <pre>{(result.sql_queries && result.sql_queries.length) ? result.sql_queries.join('\n---\n') : '—'}</pre>

            <h4>Steps</h4>
            <ol>
              {result.steps && result.steps.map((s, i) => (
                <li key={i}><strong>{s.step}</strong>: {s.detail}</li>
              ))}
            </ol>
          </div>
        )}

      </div>
    </div>
  )
}
