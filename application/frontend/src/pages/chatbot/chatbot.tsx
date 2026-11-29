import './chatbot.scss';

import DOMPurify from 'dompurify';
import { marked } from 'marked';
import React, { useEffect, useRef, useState } from 'react';
import { Prism as SyntaxHighlighter } from 'react-syntax-highlighter';
import { oneLight } from 'react-syntax-highlighter/dist/esm/styles/prism';
import { Button, Container, Form, Header, Icon } from 'semantic-ui-react';
import { Grid } from 'semantic-ui-react';

import { useEnvironment } from '../../hooks';
import { Document } from '../../types';

/** Render chatbot markdown safely for dangerouslySetInnerHTML. */
export function renderChatMarkdown(markdown: string): string {
  const parsed = marked.parse(markdown, { async: false });
  return DOMPurify.sanitize(String(parsed), { USE_PROFILES: { html: true } });
}

export const Chatbot = () => {
  type ChatAnswer = {
    timestamp: string;
    message: string;
    data: Document[] | null;
    accurate: boolean;
  };

  type ChatTurn = {
    id: number;
    timestamp: string;
    prompt: string;
    result:
      | { kind: 'pending' }
      | { kind: 'failed'; error: string }
      | { kind: 'answered'; answer: ChatAnswer };
  };

  const { apiUrl } = useEnvironment();
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [error, setError] = useState('');
  const [term, setTerm] = useState('');
  const nextTurnId = useRef(0);
  const requestInFlight = useRef(false);
  const [user, setUser] = useState('');
  const [modelName, setModelName] = useState<string>('');

  function getModelDisplayName(modelName: string): string {
    if (!modelName) {
      return 'a Large Language Model';
    }
    // Format model names for display
    if (modelName.startsWith('gemini')) {
      return `Google ${modelName.replace('gemini-', 'Gemini ').replace(/-/g, ' ')}`;
    } else if (modelName.startsWith('gpt')) {
      return `OpenAI ${modelName.toUpperCase()}`;
    }
    return modelName;
  }

  const hasMessages = turns.length > 0;
  const loading = turns.some((turn) => turn.result.kind === 'pending');
  const messagesEndRef = useRef<HTMLDivElement | null>(null);
  const messagesContainerRef = useRef<HTMLDivElement | null>(null);
  const [showScrollToBottom, setShowScrollToBottom] = useState(false);
  const shouldForceScrollRef = useRef(false);
  useEffect(() => {
    const container = messagesContainerRef.current;
    if (!container) return;

    const handleScroll = () => {
      const threshold = 64; // px from bottom
      const isNearBottom = container.scrollHeight - container.scrollTop - container.clientHeight < threshold;

      setShowScrollToBottom(!isNearBottom);
    };

    container.addEventListener('scroll', handleScroll);
    return () => container.removeEventListener('scroll', handleScroll);
  }, []);

  useEffect(() => {
    const container = messagesContainerRef.current;
    if (!container) return;

    const threshold = 120;
    const isNearBottom = container.scrollHeight - container.scrollTop - container.clientHeight < threshold;

    if (shouldForceScrollRef.current || isNearBottom) {
      container.scrollTop = container.scrollHeight;
      shouldForceScrollRef.current = false; // reset after use
    }
  }, [turns]);

  function login() {
    fetch(`${apiUrl}/auth/user`, { method: 'GET', headers: { Accept: 'application/json' } })
      .then((response) => {
        if (response.status === 200) {
          response.text().then((user) => setUser(user));
        } else {
          window.location.href = `${apiUrl}/auth/login`;
        }
      })
      .catch((error) => {
        console.error('Error checking if user is logged in:', error);
        setError(error instanceof Error ? error.message : 'Network error checking login status');
      });
  }

  useEffect(() => {
    if (user === '') {
      login();
    }
  }, []);

  function processResponse(response: string) {
    const responses = response.split('```');
    const res: React.ReactElement[] = [];

    responses.forEach((txt, i) => {
      if (i % 2 === 0) {
        res.push(
          <p
            key={i}
            dangerouslySetInnerHTML={{
              __html: renderChatMarkdown(txt),
            }}
          />
        );
      } else {
        res.push(
          <SyntaxHighlighter key={i} style={oneLight}>
            {txt}
          </SyntaxHighlighter>
        );
      }
    });

    return res;
  }

  function onSubmit() {
    if (!term.trim() || requestInFlight.current) return;
    shouldForceScrollRef.current = true;

    const turn: ChatTurn = {
      id: nextTurnId.current++,
      timestamp: new Date().toLocaleTimeString(),
      prompt: term,
      result: { kind: 'pending' },
    };
    setTerm('');
    setTurns((previous) => [...previous, turn]);
    void requestAnswer(turn);
  }

  async function requestAnswer(turn: ChatTurn) {
    if (requestInFlight.current) return;
    requestInFlight.current = true;

    const updateResult = (result: ChatTurn['result']) => {
      setTurns((previous) => previous.map((item) => (item.id === turn.id ? { ...item, result } : item)));
    };

    if (turn.result.kind === 'failed') updateResult({ kind: 'pending' });
    try {
      const response = await fetch(`${apiUrl}/completion`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify({ prompt: turn.prompt }),
      });
      if (!response.ok) {
        const text = await response.text();
        let errorMessage = response.statusText;
        try {
          const json = JSON.parse(text);
          if (json.error) errorMessage = json.error;
          else if (json.message) errorMessage = json.message;
        } catch {
          if (text) errorMessage = text;
        }
        throw new Error(errorMessage || `Error ${response.status}`);
      }

      const data = await response.json();
      setError('');
      if (data.model_name) setModelName(data.model_name);
      updateResult({
        kind: 'answered',
        answer: {
          timestamp: new Date().toLocaleTimeString(),
          message: data.response,
          data: data.table,
          accurate: data.accurate,
        },
      });
    } catch (error) {
      updateResult({
        kind: 'failed',
        error: error instanceof Error ? error.message : 'An unexpected network error occurred',
      });
    } finally {
      requestInFlight.current = false;
    }
  }

  function displayDocument(d: Document) {
    if (!d || !d.doctype) return null;

    let link = `/node/${d.doctype.toLowerCase()}/${d.name}`;
    link += d.section ? `/section/${d.section}` : `/sectionid/${d.sectionID}`;

    return (
      <div className="reference-card">
        <a href={d.hyperlink} target="_blank" rel="noopener noreferrer">
          <strong>{d.name}</strong> — section {d.section ?? d.sectionID}
        </a>
        {d.embeddingsUrl ? (
          <div className="reference-link">
            <a href={d.embeddingsUrl} target="_blank" rel="noopener noreferrer">
              Scoped source (embedding URL)
            </a>
          </div>
        ) : null}
        <div className="reference-link">
          <a href={link}>View in OpenCRE</a>
        </div>
      </div>
    );
  }

  return (
    <>
      {/* user login check moved to useEffect */}

      <Grid textAlign="center" verticalAlign="middle" className="chatbot-layout">
        <Grid.Column>
          <Header as="h1" className="chatbot-title">
            OWASP OpenCRE Chat
          </Header>

          <Container>
            <div className={`chat-container ${hasMessages ? 'chat-active' : 'chat-landing'}`}>
              <div className="chat-surface">
                {' '}
                {error && (
                  <div className="ui negative message">
                    <div className="header">Error</div>
                    <p>{error}</p>
                  </div>
                )}
                <div className="chat-messages" ref={messagesContainerRef}>
                  {turns.map((turn) => {
                    const answer = turn.result.kind === 'answered' ? turn.result.answer : null;
                    return (
                      <React.Fragment key={turn.id}>
                        <div className="chat-message user">
                          <div className="message-card">
                            <div className="message-header">
                              <span className="message-role">user</span>
                              <span className="message-timestamp">{turn.timestamp}</span>
                            </div>
                            <div className="message-body">{processResponse(turn.prompt)}</div>
                            {turn.result.kind === 'failed' && (
                              <div className="message-delivery-error">
                                <p role="alert">{turn.result.error}</p>
                                <Button
                                  type="button"
                                  basic
                                  color="blue"
                                  size="small"
                                  disabled={loading}
                                  onClick={() => void requestAnswer(turn)}
                                >
                                  Retry
                                </Button>
                              </div>
                            )}
                          </div>
                        </div>
                        {answer && (
                          <div className="chat-message assistant">
                            <div className="message-card">
                              <div className="message-header">
                                <span className="message-role">assistant</span>
                                <span className="message-timestamp">{answer.timestamp}</span>
                              </div>
                              <div className="message-body">{processResponse(answer.message)}</div>

                              {answer.data && answer.data.length > 0 && (
                                <div className="references">
                                  <div className="references-title">References</div>
                                  {answer.data.map((d, i) => (
                                    <React.Fragment key={i}>{displayDocument(d)}</React.Fragment>
                                  ))}
                                </div>
                              )}

                              {!answer.accurate && (
                                <div className="accuracy-warning">
                                  This answer could not be fully verified against OpenCRE sources. Please
                                  validate independently.
                                </div>
                              )}
                            </div>
                          </div>
                        )}
                        {turn.result.kind === 'pending' && (
                          <div className="chat-message assistant">
                            <div
                              className="message-card typing-indicator"
                              role="status"
                              aria-label="Waiting for an answer"
                            >
                              <span className="dot" />
                              <span className="dot" />
                              <span className="dot" />
                            </div>
                          </div>
                        )}
                      </React.Fragment>
                    );
                  })}
                  <div ref={messagesEndRef} />
                </div>
                {showScrollToBottom && (
                  <button
                    className="scroll-to-bottom"
                    onClick={() => {
                      const container = messagesContainerRef.current;
                      if (container) {
                        shouldForceScrollRef.current = true;
                        container.scrollTop = container.scrollHeight;
                        setShowScrollToBottom(false);
                      }
                    }}
                    aria-label="Scroll to latest message"
                  >
                    <Icon name="arrow down" className="scroll-icon" />
                  </button>
                )}
                <Form className="chat-input" size="large" onSubmit={onSubmit}>
                  <Form.Input
                    fluid
                    value={term}
                    onChange={(e) => setTerm(e.target.value)}
                    placeholder="Type your infosec question here…"
                  />
                  <Button type="submit" primary fluid size="small" disabled={loading || !term.trim()}>
                    <Icon name="send" /> Ask
                  </Button>
                </Form>
              </div>
            </div>

            <div className="chatbot-disclaimer">
              <i>
                Answers are generated by {getModelDisplayName(modelName)} Large Language Model, which uses the
                internet as training data, plus collected key cybersecurity standards from{' '}
                <a href="https://opencre.org">OpenCRE</a> as the preferred source. This leads to more reliable
                answers and adds references, but note: it is still generative AI which is never guaranteed
                correct.
                <br />
                <br />
                Model operation is generously sponsored by{' '}
                <a href="https://www.softwareimprovementgroup.com">Software Improvement Group</a>.
                <br />
                <br />
                Privacy & Security: Your question is sent to Heroku, the hosting provider for OpenCRE, and
                then to GCP, all via protected connections. Your data isn't stored on OpenCRE servers. The
                OpenCRE team employed extensive measures to ensure privacy and security. To review the code:
                https://github.com/owasp/OpenCRE
              </i>
            </div>
          </Container>
        </Grid.Column>
      </Grid>
    </>
  );
};
